FROM rhysd/actionlint:1.7.12 AS actionlint

FROM koalaman/shellcheck:v0.11.0 AS shellcheck

FROM hashicorp/terraform:1.17.2 AS terraform

FROM scratch AS bibliography

FROM python:3.12.16-slim-bookworm AS test
ENV HOME=/tmp \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    CHECKPOINT_DISABLE=1 \
    BIBLIOGRAPHY_DIRECTORY=/bibliography
WORKDIR /workspace
COPY --from=actionlint /usr/local/bin/actionlint /usr/local/bin/actionlint
COPY --from=shellcheck /bin/shellcheck /usr/local/bin/shellcheck
COPY --from=terraform /bin/terraform /usr/local/bin/terraform
COPY tests/requirements.txt tests/requirements.txt
RUN pip install --no-cache-dir --requirement tests/requirements.txt
COPY --from=bibliography / /bibliography/
COPY --chown=nobody:nogroup . .
RUN mkdir .git && chown nobody:nogroup . .git
USER nobody
RUN actionlint -shellcheck=shellcheck -pyflakes= -no-color .github/workflows/*.yml
RUN python -m pytest
