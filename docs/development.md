# Development setup

Use Git, uv, Python 3.12, and Docker with Compose v2. Node.js is reserved for frontend work. VS Code can open the repository root and use the backend virtual environment once installed.

The initial workspace had Git 2.54.0, Python 3.14.7, and Node.js 22.14.0 on PATH. Python 3.12, uv, Docker, and Compose were absent. The GitHub default branch was `main` and the initial commit contained the project license. The workspace was empty before cloning.

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and [Docker with Compose](https://docs.docker.com/compose/install/). Run `uv python install 3.12` and verify the Docker daemon with `docker info`. Copy `.env.example` to `.env` for local development and keep your overrides out of Git.
