(() => {
  const toast = document.querySelector("[data-toast]");
  const toastMessage = document.querySelector("[data-toast-message]");
  let toastTimer;

  function showToast(message) {
    if (!toast) return;
    if (toastMessage) toastMessage.textContent = message;
    toast.classList.add("show");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => toast.classList.remove("show"), 2600);
  }

  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";

  const variantSelect = document.querySelector("[data-variant-select]");
  const variantPrice = document.querySelector("[data-product-price]");
  const variantStockCopy = document.querySelector("[data-stock-copy]");
  const variantSku = document.querySelector("[data-product-sku]");
  const buyNowLink = document.querySelector("[data-buy-now-link]");
  const addProductButton = document.querySelector("#add-product-form button[type=submit]");
  function updateSelectedVariant() {
    const option = variantSelect?.selectedOptions?.[0];
    if (!option) return;
    const currency = variantPrice?.dataset.currency || "INR";
    const amount = Number(option.dataset.price || 0) / 100;
    if (variantPrice) {
      try { variantPrice.textContent = new Intl.NumberFormat("en-IN", { style: "currency", currency }).format(amount); }
      catch (_error) { variantPrice.textContent = `${currency} ${amount.toFixed(2)}`; }
    }
    const stock = Number(option.dataset.inventory || 0);
    if (variantStockCopy) variantStockCopy.textContent = stock ? `${stock} available for this option` : "Currently out of stock";
    if (variantSku) variantSku.textContent = option.dataset.sku || "";
    if (addProductButton) addProductButton.disabled = stock < 1;
    if (buyNowLink) {
      const target = new URL(buyNowLink.href, window.location.origin);
      target.searchParams.set("variant", option.value);
      buyNowLink.href = target.pathname + target.search;
      buyNowLink.setAttribute("aria-disabled", String(stock < 1));
      buyNowLink.classList.toggle("is-disabled", stock < 1);
    }
  }
  variantSelect?.addEventListener("change", updateSelectedVariant);
  updateSelectedVariant();
  document.querySelector("[data-print-page]")?.addEventListener("click", () => window.print());

  const planChoices = [...document.querySelectorAll("[data-plan-price]")];
  const paymentReference = document.querySelector("[data-payment-reference]");
  const paymentHelp = document.querySelector("[data-payment-help]");
  const planQrBox = document.querySelector("[data-plan-qr-box]");
  const planQrImg = document.querySelector("[data-plan-qr-img]");
  const planQrAmount = document.querySelector("[data-plan-qr-amount]");
  const planUpiLink = document.querySelector("[data-plan-upi-link]");
  const planFreeNote = document.querySelector("[data-plan-free-note]");
  function updatePlanPaymentState() {
    if (!planChoices.length || !paymentReference) return;
    const selected = planChoices.find((choice) => choice.checked);
    const paidPlan = Number(selected?.dataset.planPrice || 0) > 0;
    paymentReference.required = paidPlan;
    paymentReference.setAttribute("aria-required", String(paidPlan));
    if (paymentHelp) {
      paymentHelp.textContent = paidPlan
        ? "Required for the selected paid plan. Use 8–32 letters or numbers exactly as shown in your UPI app."
        : "Optional for the free Starter plan; leave blank when no payment is due.";
    }
    if (planQrBox) planQrBox.hidden = !paidPlan;
    if (planFreeNote) planFreeNote.hidden = paidPlan;
    if (paidPlan && selected) {
      if (planQrImg && selected.dataset.planQrUrl) {
        planQrImg.src = selected.dataset.planQrUrl;
        planQrImg.alt = `Dynamic UPI QR code for ${selected.dataset.planName || "selected"} plan`;
      }
      if (planQrAmount) {
        planQrAmount.textContent = `${selected.dataset.planName || ""} · ${selected.dataset.planPriceLabel || ""}`;
      }
      if (planUpiLink && selected.dataset.planUpiUri) {
        planUpiLink.href = selected.dataset.planUpiUri;
      }
    }
    planChoices.forEach((choice) => choice.closest(".seller-plan-card")?.classList.toggle("selected", choice.checked));
  }
  planChoices.forEach((choice) => choice.addEventListener("change", updatePlanPaymentState));
  updatePlanPaymentState();

  const paymentMethods = [...document.querySelectorAll("[data-payment-method]")];
  const upiOptions = document.querySelector("[data-upi-options]");
  const checkoutButton = document.querySelector("[data-checkout-button]");
  const paymentNote = document.querySelector("[data-payment-note]");
  const totalLabels = document.querySelectorAll("[data-total-label]");
  function updateCheckoutPayment() {
    if (!paymentMethods.length) return;
    const isUpi = paymentMethods.find((method) => method.checked)?.value === "upi";
    if (upiOptions) upiOptions.hidden = !isUpi;
    document.querySelectorAll("[data-upi-reference]").forEach((input) => {
      input.required = isUpi;
      input.setAttribute("aria-required", String(isUpi));
    });
    document.querySelectorAll("[data-payment-choice]").forEach((choice) => {
      choice.classList.toggle("selected", Boolean(choice.querySelector("[data-payment-method]")?.checked));
    });
    if (checkoutButton) {
      checkoutButton.innerHTML = isUpi
        ? 'Place UPI order <span>→</span>'
        : 'Place cash-on-delivery order <span>→</span>';
    }
    if (paymentNote) {
      paymentNote.textContent = isUpi
        ? "Your UPI references will be sent to the relevant sellers for payment verification."
        : "Payment is due to the seller when your order arrives.";
    }
    totalLabels.forEach((label) => {
      label.textContent = isUpi ? "Total to pay to sellers" : "Total due on delivery";
    });
  }
  paymentMethods.forEach((method) => method.addEventListener("change", updateCheckoutPayment));
  updateCheckoutPayment();

  const qrDialog = document.querySelector("[data-qr-dialog]");
  const qrZoomImage = qrDialog?.querySelector("[data-qr-zoom]");
  document.querySelectorAll("[data-qr-open]").forEach((button) => {
    button.addEventListener("click", () => {
      if (!qrDialog || !qrZoomImage) return;
      qrZoomImage.src = button.dataset.qrSrc || "";
      qrZoomImage.alt = button.dataset.qrAlt || "Seller payment QR";
      if (typeof qrDialog.showModal === "function") qrDialog.showModal();
      else qrDialog.setAttribute("open", "");
    });
  });
  qrDialog?.addEventListener("click", (event) => {
    if (event.target === qrDialog && typeof qrDialog.close === "function") qrDialog.close();
  });

  const navToggle = document.querySelector("[data-nav-toggle]");
  const siteNav = document.querySelector("[data-site-nav]");
  navToggle?.addEventListener("click", () => {
    const open = siteNav?.classList.toggle("open") ?? false;
    navToggle.setAttribute("aria-expanded", String(open));
  });
  siteNav?.querySelectorAll("a").forEach((link) => {
    link.addEventListener("click", () => {
      siteNav.classList.remove("open");
      navToggle?.setAttribute("aria-expanded", "false");
    });
  });

  const sidebar = document.querySelector("#sidebar");
  const menuToggle = document.querySelector("[data-menu-toggle]");
  menuToggle?.addEventListener("click", () => {
    const open = sidebar?.classList.toggle("open") ?? false;
    menuToggle.setAttribute("aria-expanded", String(open));
  });
  document.addEventListener("click", (event) => {
    if (sidebar?.classList.contains("open") && !sidebar.contains(event.target) && !menuToggle?.contains(event.target)) {
      sidebar.classList.remove("open");
      menuToggle?.setAttribute("aria-expanded", "false");
    }
  });

  document.querySelectorAll("[data-add-to-cart]").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const button = form.querySelector("button[type='submit']");
      if (button) button.disabled = true;
      try {
        const response = await fetch(form.action, {
          method: "POST",
          headers: { Accept: "application/json", "X-CSRFToken": csrfToken },
          body: new FormData(form),
        });
        const result = await response.json();
        if (!response.ok) {
          showToast(result.message || "Could not add this item.");
          return;
        }
        document.querySelectorAll("[data-cart-count]").forEach((badge) => {
          badge.textContent = result.cart_count;
        });
        showToast(result.message || "Added to your cart");
      } catch (_error) {
        showToast("Something went wrong. Please try again.");
      } finally {
        if (button) button.disabled = false;
      }
    });
  });

  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.confirm || "Are you sure?")) event.preventDefault();
    });
  });

  const tableSearch = document.querySelector("[data-table-search]");
  const categoryFilter = document.querySelector("[data-category-filter]");
  const inventorySort = document.querySelector("[data-inventory-sort]");
  function updateInventoryTable() {
    const body = document.querySelector(".inventory-table tbody");
    if (!body) return;
    const query = tableSearch?.value.trim().toLowerCase() || "";
    const category = categoryFilter?.value || "all";
    const rows = [...body.querySelectorAll("tr")];
    rows.forEach((row) => {
      row.hidden = (query && !row.textContent.toLowerCase().includes(query)) || (category !== "all" && row.dataset.category !== category);
    });
    const sort = inventorySort?.value || "stock";
    rows.sort((a, b) => {
      if (sort === "name") return a.dataset.name.localeCompare(b.dataset.name);
      if (sort === "price") return Number(a.dataset.price) - Number(b.dataset.price);
      return Number(a.dataset.stock) - Number(b.dataset.stock);
    }).forEach((row) => body.append(row));
  }
  tableSearch?.addEventListener("input", updateInventoryTable);
  categoryFilter?.addEventListener("change", updateInventoryTable);
  inventorySort?.addEventListener("change", updateInventoryTable);

  const globalSearch = document.querySelector(".global-search input");
  globalSearch?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      const role = document.body.dataset.role;
      const target = role === "owner" ? "/owner/sellers" : role === "seller" ? "/seller/products" : "/marketplace";
      window.location.href = `${target}?q=${encodeURIComponent(globalSearch.value.trim())}`;
    }
  });

  const chatForm = document.querySelector("[data-ai-form]");
  const chatMessages = document.querySelector("[data-chat-messages]");
  const chatInput = chatForm?.querySelector("input[name='message']");

  function appendMessage(text, kind) {
    if (!chatMessages) return;
    const message = document.createElement("div");
    message.className = `message ${kind === "user" ? "user-message" : "ai-message"}`;
    const bubble = document.createElement("div");
    bubble.textContent = text;
    if (kind === "assistant") {
      const icon = document.createElement("span");
      icon.className = "ai-avatar small";
      icon.textContent = "✦";
      message.append(icon, bubble);
    } else {
      message.append(bubble);
    }
    chatMessages.append(message);
    chatMessages.scrollTop = chatMessages.scrollHeight;
  }

  async function askAssistant(message) {
    if (!message) return;
    appendMessage(message, "user");
    if (chatInput) chatInput.value = "";
    const sendButton = chatForm?.querySelector("button[type='submit']");
    if (sendButton) sendButton.disabled = true;
    try {
      const response = await fetch("/seller/assistant", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRFToken": csrfToken },
        body: JSON.stringify({ message }),
      });
      if (!response.ok) throw new Error("Assistant unavailable");
      const result = await response.json();
      appendMessage(result.answer, "assistant");
    } catch (_error) {
      appendMessage("I could not reach the assistant just now. Please try again.", "assistant");
    } finally {
      if (sendButton) sendButton.disabled = false;
      chatInput?.focus();
    }
  }

  chatForm?.addEventListener("submit", (event) => {
    event.preventDefault();
    askAssistant(chatInput?.value.trim() || "");
  });
  document.querySelectorAll("[data-ai-prompt]").forEach((button) => {
    button.addEventListener("click", () => askAssistant(button.dataset.aiPrompt || ""));
  });

  const bugModal = document.querySelector("[data-bug-modal]");
  const bugForm = document.querySelector("[data-bug-form]");
  const bugClose = document.querySelector("[data-bug-close]");
  const bugOpeners = document.querySelectorAll("[data-bug-open]");
  const bugSummary = document.querySelector("#bug-summary");
  function closeBugModal() {
    if (!bugModal) return;
    bugModal.hidden = true;
    document.body.classList.remove("modal-open");
  }
  bugOpeners.forEach((button) => button.addEventListener("click", () => {
    if (!bugModal) return;
    bugModal.hidden = false;
    document.body.classList.add("modal-open");
    bugSummary?.focus();
  }));
  bugClose?.addEventListener("click", closeBugModal);
  bugModal?.addEventListener("click", (event) => {
    if (event.target === bugModal) closeBugModal();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && bugModal && !bugModal.hidden) closeBugModal();
  });
  bugForm?.addEventListener("submit", (event) => {
    event.preventDefault();
    const data = new FormData(bugForm);
    const subject = encodeURIComponent(`[Veyrnook Bug] ${data.get("category")}: ${data.get("summary")}`);
    const body = encodeURIComponent(
      `Issue area: ${data.get("category")}\nSummary: ${data.get("summary")}\n\nDetails:\n${data.get("details")}\n\nPage: ${window.location.href}\nViewport: ${window.innerWidth} × ${window.innerHeight}`
    );
    closeBugModal();
    window.location.href = `mailto:sumanofficial.dev@gmail.com?subject=${subject}&body=${body}`;
  });

  const imageInput = document.querySelector("[data-image-input]");
  const imagePreview = document.querySelector("[data-image-preview]");
  const previewImage = imagePreview?.querySelector("img") || document.querySelector("[data-current-image]");
  const imageName = document.querySelector("[data-image-name]");
  let previewUrl;
  imageInput?.addEventListener("change", () => {
    const file = imageInput.files?.[0];
    if (!file) return;
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(file);
    if (previewImage) previewImage.src = previewUrl;
    if (imageName) imageName.textContent = file.name;
    if (imagePreview) imagePreview.hidden = false;
  });
})();

(() => {
  const gallery = document.querySelector("[data-editorial]");
  if (gallery) {
    const slides = Array.from(gallery.querySelectorAll("[data-story]"));
    const controls = gallery.querySelector("[data-story-controls]");
    let active = 0;
    controls.hidden = slides.length < 2;
    controls.querySelectorAll("[data-step]").forEach((button) => {
      button.addEventListener("click", () => {
        slides[active].hidden = true;
        active = (active + Number(button.dataset.step) + slides.length) % slides.length;
        slides[active].hidden = false;
        controls.querySelector("[data-story-number]").textContent = String(active + 1).padStart(2, "0");
      });
    });
  }
  document.querySelectorAll("[data-auto-submit]").forEach((select) => {
    select.addEventListener("change", () => select.form.requestSubmit());
  });
  const account = document.querySelector(".vn-account");
  document.addEventListener("click", (event) => {
    if (account?.open && !account.contains(event.target)) account.open = false;
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && account?.open) {
      account.open = false;
      account.querySelector("summary").focus();
    }
    if (event.key === "/" && !event.metaKey && !event.ctrlKey && !event.altKey &&
        !event.target.closest("input, textarea, select, [contenteditable]")) {
      const search = document.querySelector("[data-shop-search]");
      if (search?.offsetParent) { event.preventDefault(); search.focus(); }
    }
  });
})();
