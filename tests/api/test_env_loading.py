"""load_env exports .env values without overriding real environment variables."""

from fynsys_py.api.app import load_env

DUMMY = "cloudinary://key:secret@name"


def test_load_env_exports_value(tmp_path, monkeypatch):
    monkeypatch.delenv("CLOUDINARY_URL", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(f"CLOUDINARY_URL={DUMMY}\n")

    assert load_env(env_file) is True

    import os

    assert os.environ["CLOUDINARY_URL"] == DUMMY
    monkeypatch.delenv("CLOUDINARY_URL")


def test_load_env_does_not_override_existing(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDINARY_URL", "cloudinary://real:real@real")
    env_file = tmp_path / ".env"
    env_file.write_text(f"CLOUDINARY_URL={DUMMY}\n")

    load_env(env_file)

    import os

    assert os.environ["CLOUDINARY_URL"] == "cloudinary://real:real@real"
