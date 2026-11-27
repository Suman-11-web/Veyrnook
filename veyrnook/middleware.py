class BrowserHeaders:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.setdefault("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; "
                            "style-src 'self'; script-src 'self'; object-src 'none'; "
                            "form-action 'self'; frame-ancestors 'none'; base-uri 'self'")
        return response
