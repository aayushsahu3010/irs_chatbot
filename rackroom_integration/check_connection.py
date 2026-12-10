import logging

from rackroom import GatewayError, RackRoom
from rackroom_config import GatewayConfig


def main():
    logging.basicConfig(level=logging.INFO)
    try:
        config = GatewayConfig.from_env()
        with RackRoom(config) as gateway:
            count = len(gateway.models())
        print(f"Authenticated model discovery returned {count} model(s).")
    except (GatewayError, ValueError) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
