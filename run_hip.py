
import argparse

import uvicorn

from providers.app import create_app
from providers.config import HIP_NUMBERS


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("number", type=int, choices=HIP_NUMBERS)
    number = parser.parse_args().number
    uvicorn.run(create_app(number), host="127.0.0.1", port=8000 + number)
