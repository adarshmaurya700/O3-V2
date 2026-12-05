"""Run the O3 V2 synthetic campus on its dedicated loopback port."""

import os

import uvicorn

from local_runtime import PROJECT_ROOT, database_path


def main():
    os.chdir(PROJECT_ROOT)
    settings = PROJECT_ROOT / ".env"
    if settings.exists():
        for line in settings.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            name, separator, value = line.partition("=")
            if not separator or not name.isidentifier() or not name.startswith("O3V2_"):
                raise SystemExit("Use O3V2_NAME=value on each setting line in .env")
            os.environ[name] = value

    # Hosted-mode validation also needs the absolute path before importing the API.
    analyst = os.getenv("O3V2_ANALYST_WORKFLOW") == "1"
    path = database_path("analyst.sqlite" if analyst else "campus.sqlite")
    path.parent.mkdir(parents=True, exist_ok=True)
    os.environ["O3V2_DB"] = str(path)
    uvicorn.run("api:app", host="127.0.0.1", port=8027, workers=1)


if __name__ == "__main__":
    main()
