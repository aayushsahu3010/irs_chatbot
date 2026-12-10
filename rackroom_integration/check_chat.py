import argparse
import logging
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont

from rackroom import GatewayError, RackRoom
from rackroom_config import GatewayConfig


def check(label, passed):
    if not passed:
        raise GatewayError(f"{label} did not match the synthetic fixture")
    print(f"{label} passed.")


def check_vision(gateway):
    with Image.new("RGB", (720, 180), "white") as image:
        draw = ImageDraw.Draw(image)
        draw.rectangle((25, 30, 125, 130), fill="blue")
        draw.text((170, 60), "INVOICE 4827", font=ImageFont.load_default(size=40), fill="black")
        with BytesIO() as output:
            image.save(output, format="PNG")
            png = output.getvalue()
        color = gateway.understand_image(png, "What color is the square? Answer in English.")
        check("Image understanding", "blue" in color.lower())
        check("Image OCR", "4827" in gateway.ocr_image(png))
        with TemporaryDirectory() as directory:
            pdf = Path(directory) / "scan.pdf"
            image.save(pdf, format="PDF")
            pages = list(gateway.pdf_pages(pdf))
            check("Scanned PDF OCR", len(pages) == 1 and pages[0][2] == "vision_ocr"
                  and "4827" in pages[0][1])


def main():
    parser = argparse.ArgumentParser(description="Run synthetic RackRoom chat checks.")
    parser.add_argument("--vision", action="store_true")
    parser.add_argument("--stream", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    english = [{"role": "user", "content": "What is twelve plus seven? Reply with digits."}]
    hindi = [{"role": "user", "content": "भारत की राजधानी क्या है? हिंदी में उत्तर दें।"}]
    try:
        with RackRoom(GatewayConfig.from_env()) as gateway:
            check("English chat", "19" in gateway.chat(english))
            check("Hindi chat", "दिल्ली" in gateway.chat(hindi))
            if args.stream:
                check("Streaming", "19" in "".join(gateway.stream_chat(english)))
            if args.vision:
                check_vision(gateway)
    except (GatewayError, ValueError) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
