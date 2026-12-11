# fynsys-py

## Run

1. Apply migrations first: `alembic upgrade head`.
2. Set `CLOUDINARY_URL` in `.env` as `cloudinary://<api_key>:<api_secret>@<cloud_name>`. Percent-encode special characters in the secret.
3. Start the API: `uv run fastapi dev src/fynsys_py/api/app.py`
