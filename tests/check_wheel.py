"""Check the built wheel before installation, without importing the extension."""

from pathlib import Path
import sys
from zipfile import ZipFile


src = Path(__file__).resolve().parents[1] / 'src'
package = Path('al_munazzim/specterext/realized_price')
# Allow only source modules and reviewed assets, not price histories of any format.
payload = {path.relative_to(src) for path in (src / package).glob('*.py')}
payload.update({
    package / 'templates/realized_price/index.jinja',
    package / 'templates/realized_price/wallet.jinja',
    package / 'static/realized_price/img/logo.svg',
})

wheel, = sys.argv[1:]
distribution, version, _ = Path(wheel).name.split('-', 2)
metadata = f'{distribution}-{version}.dist-info/'
allowed_metadata = {metadata + name for name in (
    'METADATA', 'WHEEL', 'RECORD', 'top_level.txt', 'LICENSE', 'licenses/LICENSE',
)}
expected = {path.as_posix() for path in payload}
with ZipFile(wheel) as archive:
    names = archive.namelist()
    if len(names) != len(set(names)):
        raise SystemExit('Duplicate wheel entries')
    actual = set(names) - allowed_metadata
    if actual != expected:
        raise SystemExit(f'Missing: {sorted(expected - actual)}; unexpected: {sorted(actual - expected)}')
    for name in sorted(expected):
        data = archive.read(name)
        if not data or data != (src / name).read_bytes():
            raise SystemExit(f'Empty or modified wheel entry: {name}')
print(f'Verified {len(expected)} extension files against source')
