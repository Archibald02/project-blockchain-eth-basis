"""Optional rebuild: download the specific public archives from Binance Vision."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from time import sleep
from urllib.request import urlopen
from zipfile import ZipFile

from prepare_market import MONTHS

ROOT = 'https://data.binance.vision/data'
TARGET = Path('data/binance_archives')
STEMS = {
    'spot': 'spot/monthly/klines/ETHUSDT/1h/ETHUSDT-1h',
    'perp': 'futures/um/monthly/klines/ETHUSDT/1h/ETHUSDT-1h',
    'mark': 'futures/um/monthly/markPriceKlines/ETHUSDT/1h/ETHUSDT-1h',
    'funding': 'futures/um/monthly/fundingRate/ETHUSDT/ETHUSDT-fundingRate',
}


def download(job):
    name, stem, period = job
    path = TARGET / f'{name}-{period}.zip'
    if path.exists():
        return
    for attempt in range(4):
        try:
            with urlopen(f'{ROOT}/{stem}-{period}.zip', timeout=25) as response:
                content = response.read()
            with ZipFile(BytesIO(content)) as archive:
                if archive.testzip() is not None:
                    raise ValueError(f'ZIP checksum failed for {path.name}')
            path.write_bytes(content)
            return
        except (OSError, ValueError):
            if attempt == 3:
                raise
            sleep(1)


if __name__ == '__main__':
    TARGET.mkdir(parents=True, exist_ok=True)
    jobs = [(name, stem, month) for name, stem in STEMS.items() for month in MONTHS]
    jobs.append(('mark', STEMS['mark'].replace('/monthly/', '/daily/'), '2026-06-29'))
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(download, jobs))
