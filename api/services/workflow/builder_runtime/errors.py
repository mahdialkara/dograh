"""Customer-safe model failures carried through the builder event stream."""

import httpx
from fastapi import HTTPException

from api.errors.failure import (
    DograhFailure,
    ErrorSource,
    classify_exception,
)


def classify_builder_failure(exc: Exception, provider: str) -> DograhFailure:
    return classify_exception(exc, source=ErrorSource.LLM, provider=provider)


class BuilderModelError(HTTPException):
    def __init__(
        self,
        failure: DograhFailure,
        *,
        upstream_status_code: int | None = None,
    ) -> None:
        status_code = 503
        # The fall-through: an upstream 5xx or a failed connection.
        message = "Your model provider is unavailable. Try again later."
        if failure.code.endswith("-timeout") or upstream_status_code in {408, 504}:
            status_code = 504
            message = "Your model provider did not respond in time. Try again."
        elif upstream_status_code in {401, 403}:
            status_code = upstream_status_code
            message = (
                "Your model provider rejected the API key. Check the text "
                "model connection on the Models page, then try again."
            )
        elif upstream_status_code == 429:
            status_code = 429
            message = "Your model provider is rate limiting requests. Try again later."
        elif upstream_status_code is not None and 400 <= upstream_status_code < 500:
            status_code = upstream_status_code
            message = (
                "Your model provider rejected the builder request "
                f"(HTTP {upstream_status_code})."
            )
            if upstream_status_code in {400, 422}:
                # What a model without tool calling usually answers with.
                message += " Check that your default text model supports tool calling."
        super().__init__(status_code=status_code, detail=message)
        self.error_code = failure.code
        self.retryable = failure.retryable
        self.upstream_status_code = upstream_status_code

    def event(self) -> dict:
        return {
            "type": "error",
            "message": self.detail,
            "status_code": self.status_code,
            "error_code": self.error_code,
            "retryable": self.retryable,
            "upstream_status_code": self.upstream_status_code,
        }
