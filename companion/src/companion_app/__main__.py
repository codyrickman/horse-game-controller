"""Entry point: `python -m companion_app` or the `horse-companion` script."""

from companion_app.app import App


def main() -> None:
    App().run()


if __name__ == "__main__":
    main()
