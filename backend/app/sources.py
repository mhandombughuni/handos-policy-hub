from typing import Annotated

from pydantic import AfterValidator, HttpUrl


def validate_source(url: HttpUrl) -> HttpUrl:
    if url.scheme != "https" or url.username is not None or url.password is not None:
        raise ValueError("Use an HTTPS source URL without URL user information")
    if len(str(url)) > 2048:
        raise ValueError("Source URL must be at most 2048 characters")
    return url


SourceUrl = Annotated[HttpUrl, AfterValidator(validate_source)]
