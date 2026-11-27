"""Zero-dependency ISO/IEC 18004 QR code SVG generator (Byte mode, ECC Level M, Versions 1–10)."""
from urllib.parse import quote

# (total_data_codewords, ec_per_block, g1_blocks, g1_data_cw, g2_blocks, g2_data_cw)
_VERSION_SPECS = {
    1: (16, 10, 1, 16, 0, 0),
    2: (28, 16, 1, 28, 0, 0),
    3: (44, 26, 1, 44, 0, 0),
    4: (64, 18, 2, 32, 0, 0),
    5: (86, 24, 2, 43, 0, 0),
    6: (108, 16, 4, 27, 0, 0),
    7: (124, 18, 4, 31, 0, 0),
    8: (154, 22, 2, 38, 2, 39),
    9: (182, 22, 3, 36, 2, 37),
    10: (216, 26, 4, 43, 1, 44),
}

_ALIGNMENT_CENTERS = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
}

# GF(256) with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11D)
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree):
    poly = [1]
    for i in range(degree):
        factor = [1, _GF_EXP[i]]
        result = [0] * (len(poly) + 1)
        for j, a in enumerate(poly):
            for k, b in enumerate(factor):
                result[j + k] ^= _gf_mul(a, b)
        poly = result
    return poly


def _rs_remainder(data, ec_count):
    gen = _rs_generator(ec_count)
    buf = list(data) + [0] * ec_count
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data):]


def _pick_version(byte_len):
    for version, (data_cw, *_rest) in _VERSION_SPECS.items():
        cc_bits = 8 if version <= 9 else 16
        capacity_bytes = (data_cw * 8 - 4 - cc_bits) // 8
        if byte_len <= capacity_bytes:
            return version
    raise ValueError("Payload too long for QR versions 1–10.")


def _encode_codewords(payload_bytes, version):
    data_cw, ec_cw, g1_blocks, g1_data, g2_blocks, g2_data = _VERSION_SPECS[version]
    bits = []

    def push(val, width):
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(payload_bytes), 8 if version <= 9 else 16)
    for b in payload_bytes:
        push(b, 8)

    max_bits = data_cw * 8
    terminator = min(4, max_bits - len(bits))
    push(0, terminator)
    if len(bits) % 8:
        push(0, 8 - (len(bits) % 8))

    codewords = []
    for i in range(0, len(bits), 8):
        byte = 0
        for b in bits[i:i + 8]:
            byte = (byte << 1) | b
        codewords.append(byte)

    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(codewords) < data_cw:
        codewords.append(pad_bytes[pad_idx % 2])
        pad_idx += 1

    # Split into RS blocks and compute EC codewords
    data_blocks = []
    ec_blocks = []
    offset = 0
    for _ in range(g1_blocks):
        block = codewords[offset:offset + g1_data]
        offset += g1_data
        data_blocks.append(block)
        ec_blocks.append(_rs_remainder(block, ec_cw))
    for _ in range(g2_blocks):
        block = codewords[offset:offset + g2_data]
        offset += g2_data
        data_blocks.append(block)
        ec_blocks.append(_rs_remainder(block, ec_cw))

    # Interleave data codewords, then EC codewords
    interleaved = []
    max_data_len = max(len(b) for b in data_blocks)
    for i in range(max_data_len):
        for b in data_blocks:
            if i < len(b):
                interleaved.append(b[i])
    for i in range(ec_cw):
        for b in ec_blocks:
            interleaved.append(b[i])
    return interleaved


def _format_bits(mask):
    # ECC Level M indicator = 0b00
    data = (0b00 << 3) | mask
    rem = data << 10
    for i in range(4, -1, -1):
        if rem & (1 << (i + 10)):
            rem ^= 0x537 << i
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version):
    rem = version << 12
    for i in range(5, -1, -1):
        if rem & (1 << (i + 12)):
            rem ^= 0x1F25 << i
    return (version << 12) | rem


def _build_matrix(payload_bytes):
    version = _pick_version(len(payload_bytes))
    size = 17 + 4 * version
    codewords = _encode_codewords(payload_bytes, version)

    modules = [[False] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_fn(r, c, val):
        if 0 <= r < size and 0 <= c < size:
            modules[r][c] = bool(val)
            reserved[r][c] = True

    # Finder patterns + separators
    for fr, fc in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = fr + dr, fc + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_fn(r, c, in_outer and (on_border or in_center))

    # Timing patterns
    for i in range(8, size - 8):
        set_fn(6, i, i % 2 == 0)
        set_fn(i, 6, i % 2 == 0)

    # Alignment patterns
    centers = _ALIGNMENT_CENTERS[version]
    for cr in centers:
        for cc in centers:
            if reserved[cr][cc]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = max(abs(dr), abs(dc)) != 1
                    set_fn(cr + dr, cc + dc, val)

    # Reserve format info areas & dark module
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        reserved[size - 1 - i][8] = True
    set_fn(size - 8, 8, True)

    # Version info areas (version >= 7)
    if version >= 7:
        vbits = _version_bits(version)
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            r = i // 3
            c = size - 11 + (i % 3)
            set_fn(r, c, bit)
            set_fn(c, r, bit)

    # Place data bits
    bit_stream = []
    for cw in codewords:
        for shift in range(7, -1, -1):
            bit_stream.append(bool((cw >> shift) & 1))

    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        row_range = range(size - 1, -1, -1) if upward else range(size)
        for row in row_range:
            for dc in (0, -1):
                c = col + dc
                if not reserved[row][c]:
                    modules[row][c] = bit_stream[bit_idx] if bit_idx < len(bit_stream) else False
                    bit_idx += 1
        upward = not upward
        col -= 2

    # Evaluate all 8 mask patterns and choose lowest penalty
    mask_fns = (
        lambda r, c: (r + c) % 2 == 0,
        lambda r, c: r % 2 == 0,
        lambda r, c: c % 3 == 0,
        lambda r, c: (r + c) % 3 == 0,
        lambda r, c: ((r // 2) + (c // 3)) % 2 == 0,
        lambda r, c: ((r * c) % 2) + ((r * c) % 3) == 0,
        lambda r, c: (((r * c) % 2) + ((r * c) % 3)) % 2 == 0,
        lambda r, c: (((r + c) % 2) + ((r * c) % 3)) % 2 == 0,
    )

    def apply_format(grid, mask):
        fbits = _format_bits(mask)
        # Top-left around finder
        coords_a = [
            (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
            (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
        ]
        # Bottom-left + top-right
        coords_b = [
            (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
            (size - 5, 8), (size - 6, 8), (size - 7, 8),
            (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
            (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
        ]
        for i in range(15):
            bit = bool((fbits >> (14 - i)) & 1)
            ra, ca = coords_a[i]
            rb, cb = coords_b[i]
            grid[ra][ca] = bit
            grid[rb][cb] = bit

    def penalty(grid):
        score = 0
        # Rule 1: 5+ same-color in row/col
        for line in grid:
            run = 1
            for i in range(1, size):
                if line[i] == line[i - 1]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        for c in range(size):
            run = 1
            for r in range(1, size):
                if grid[r][c] == grid[r - 1][c]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        # Rule 2: 2x2 blocks
        for r in range(size - 1):
            for c in range(size - 1):
                v = grid[r][c]
                if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                    score += 3
        # Rule 3: finder-like pattern
        pat_a = (True, False, True, True, True, False, True, False, False, False, False)
        pat_b = (False, False, False, False, True, False, True, True, True, False, True)
        for r in range(size):
            row = grid[r]
            for c in range(size - 10):
                seg = tuple(row[c:c + 11])
                if seg == pat_a or seg == pat_b:
                    score += 40
        for c in range(size):
            for r in range(size - 10):
                seg = tuple(grid[r + k][c] for k in range(11))
                if seg == pat_a or seg == pat_b:
                    score += 40
        # Rule 4: dark ratio balance
        dark = sum(1 for row in grid for cell in row if cell)
        ratio = abs(dark * 100 // (size * size) - 50) // 5
        score += ratio * 10
        return score

    best_grid = None
    best_score = None
    for mask_idx, mask_fn in enumerate(mask_fns):
        candidate = [
            [
                (not modules[r][c]) if (not reserved[r][c] and mask_fn(r, c)) else modules[r][c]
                for c in range(size)
            ]
            for r in range(size)
        ]
        apply_format(candidate, mask_idx)
        sc = penalty(candidate)
        if best_score is None or sc < best_score:
            best_score = sc
            best_grid = candidate

    return best_grid


def upi_uri(upi_id, payee_name, amount_paise, note=""):
    params = [
        ("pa", upi_id.strip()),
        ("pn", payee_name.strip()),
        ("am", f"{amount_paise / 100:.2f}"),
        ("cu", "INR"),
    ]
    if note:
        params.append(("tn", note.strip()[:80]))
    return "upi://pay?" + "&".join(f"{k}={quote(v, safe='@')}" for k, v in params)


def qr_svg(text, border=4, dark="#23212c", light="#ffffff"):
    matrix = _build_matrix(text.encode("utf-8"))
    size = len(matrix)
    total = size + border * 2
    paths = []
    for r, row in enumerate(matrix):
        y = r + border
        c = 0
        while c < size:
            if row[c]:
                start = c
                while c < size and row[c]:
                    c += 1
                paths.append(f"M{start + border},{y}h{c - start}v1h-{c - start}z")
            else:
                c += 1
    d = "".join(paths)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="240" height="240" role="img" shape-rendering="crispEdges">'
        f'<rect width="{total}" height="{total}" fill="{light}"/>'
        f'<path d="{d}" fill="{dark}"/>'
        f"</svg>"
    )
