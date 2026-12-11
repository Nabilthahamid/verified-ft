class HttpError(Exception):
    """A refusal with the status code the web layer should send."""
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message
