import logging

from rackroom import GatewayError, RackRoom
from rackroom_config import GatewayConfig


def main():
    logging.basicConfig(level=logging.INFO)
    try:
        with RackRoom(GatewayConfig.from_env()) as gateway:
            vectors = gateway.embed(["The sky is blue.", "आसमान नीला है।"])
        if len(vectors) != 2 or any(len(vector) != 1024 for vector in vectors):
            raise GatewayError("Expected two BGE-M3 vectors of 1024 dimensions each")
        print("English and Hindi embeddings passed the shape check.")
    except (GatewayError, ValueError) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
