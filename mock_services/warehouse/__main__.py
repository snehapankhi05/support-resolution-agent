"""Run the mock warehouse on port 9002. It does not take payments."""

import uvicorn

from mock_services.warehouse.app import create_app


def main() -> None:
    uvicorn.run(create_app(), host="127.0.0.1", port=9002, log_level="info")


if __name__ == "__main__":
    main()
