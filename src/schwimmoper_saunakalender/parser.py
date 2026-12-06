"""Only the sentence grammar verified on the official page is accepted.
No fuzzy dates, inferred years, opening hours, OCR, or whole-page matching.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
BASE = 'https://www.wuppertal.de'
TZ = ZoneInfo('Europe/Berlin')


@dataclass(frozen=True)
class Bath:
    key: str
    name: str
    subjects: tuple  # Exact sentence subjects accepted for this bath.
    path: str
    marker: str  # Text that must appear on the detail page (structure check).
    scope: str
    location: str
    teaser_required: bool

    @property
    def url(self):
        return BASE + self.path


SCHWIMMOPER = Bath(
    key='schwimmoper', name='Schwimmoper', subjects=('Die Schwimmoper',),
    path='/tourismus-freizeit/baeder/schwimmoper.php', marker='Öffnungszeiten Sauna',
    scope='Schwimmoper gesamt', location='Schwimmoper, Südstraße 29, Wuppertal',
    teaser_required=True)
# Wortlaut der Langerfeld-Seite war bei der Einrichtung nicht direkt prüfbar
# (Abruf durch Bot-Schutz gesperrt). Es gilt deshalb dieselbe strikte Satzgrammatik
# wie bei der Schwimmoper; abweichende Formulierungen erzeugen nur Warnungen.
LANGERFELD = Bath(
    key='langerfeld', name='Gartenhallenbad Langerfeld',
    subjects=('Das Gartenhallenbad Langerfeld', 'Das Gartenhallenbad', 'Das Hallenbad Langerfeld'),
    path='/tourismus-freizeit/baeder/gartenhallenbad_langerfeld.php', marker='Sauna',
    scope='Gartenhallenbad Langerfeld gesamt', location='Gartenhallenbad Langerfeld, Wuppertal',
    teaser_required=False)
BATHS = (SCHWIMMOPER, LANGERFELD)
BY_SCOPE = {bath.scope: bath for bath in BATHS}

# Kompatible Namen für bestehenden Code und Tests.
DETAIL_PATH = SCHWIMMOPER.path
DETAIL = SCHWIMMOPER.url
LANGERFELD_URL = LANGERFELD.url
OVERVIEW = BASE + '/tourismus-freizeit/baeder/staedtische_baeder.php'
SOURCES = tuple(bath.url for bath in BATHS) + (OVERVIEW,)

DATE = r'\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}\.\d{1,2}\.\d{2}'
WEEKDAY = r' \((?:Mo|Di|Mi|Do|Fr|Sa|So)\)'


def pattern(bath):
    subjects = '|'.join(re.escape(s) for s in bath.subjects)
    return re.compile(
        rf'(?:{subjects}) wird hierfür vom (?P<start>{DATE}){WEEKDAY}'
        r' ab (?P<hour>\d{2})[.:](?P<minute>\d{2}) Uhr'
        rf' bis einschließlich (?P<end>{DATE}){WEEKDAY} geschlossen\.'
    )


def german_date(value):
    day, month, year = map(int, value.split('.'))
    if len(value.split('.')[-1]) == 2:
        year += 2000  # Explicit 2000–2099 convention; never infer current year.
    return datetime(year, month, day, tzinfo=TZ)


def parse_sentence(text, bath=SCHWIMMOPER):
    match = pattern(bath).fullmatch(text)
    if not match:
        raise ValueError('Unbekanntes oder unvollständiges Schließungsformat')
    start = german_date(match['start']).replace(hour=int(match['hour']), minute=int(match['minute']))
    end = german_date(match['end']) + timedelta(days=1)
    if not start < end or end - start > timedelta(days=366):
        raise ValueError('Ungültiger oder ungewöhnlich langer Zeitraum')
    weekdays = ('Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So')
    expected = (weekdays[start.weekday()], weekdays[(end-timedelta(days=1)).weekday()])
    if tuple(re.findall(r'\((Mo|Di|Mi|Do|Fr|Sa|So)\)', text)) != expected:
        raise ValueError('Wochentag widerspricht Datum')
    if start.astimezone(timezone.utc).astimezone(TZ) != start or start.replace(fold=1).utcoffset() != start.utcoffset():
        raise ValueError('Mehrdeutige oder nicht existierende Ortszeit')
    return {'start': start.isoformat(), 'end': end.isoformat(), 'scope': bath.scope}


def _parse_blocks(blocks, bath, url, warnings, overview=False):
    events = []
    keywords = ('Sauna', 'Saunabereich') + tuple(s.split()[-1] for s in bath.subjects)
    for block in blocks:
        text = ' '.join(block.get_text(' ', strip=True).split())
        if not re.search(r'geschloss|schließ|schliess|gesperrt|entfällt', text, re.I):
            continue
        if overview:
            for subject in bath.subjects:
                marker = subject + ' wird hierfür vom '
                if marker in text:
                    text = text[text.index(marker):]
                    break
        if not any(word in text for word in keywords):
            continue
        try:
            event = parse_sentence(text, bath)
            event['source'] = url
            events.append(event)
        except ValueError as exc:
            warnings.append(f'{url} ({bath.name}): {exc}; Absatz nicht übernommen.')
    return events


def extract(html, url):
    soup = BeautifulSoup(html, 'html.parser')
    root = soup.select_one('article#SP-Content')
    if root is None:
        raise ValueError('Erwarteter Inhaltsbereich fehlt')
    warnings, events = [], []
    detail = next((bath for bath in BATHS if bath.url == url), None)
    if detail is not None:
        if detail.marker not in root.get_text(' ', strip=True):
            raise ValueError(f'{detail.name}-Seitenstruktur nicht wiedererkannt')
        if root.select('a[href$=".pdf"], img'):
            warnings.append(f'{detail.name}: PDF-/Bildinhalte werden nicht ausgewertet; Feiertagsschließungen können fehlen.')
        events = _parse_blocks(root.select('p'), detail, url, warnings)
    elif url == OVERVIEW:
        for bath in BATHS:
            blocks = root.select(f'a.SP-Teaser[href="{bath.path}"] .SP-Teaser__abstract')
            if not blocks and bath.teaser_required:
                raise ValueError(f'{bath.name}-Teaser fehlt')
            events.extend(_parse_blocks(blocks, bath, url, warnings, overview=True))
    else:
        raise ValueError('Quelle nicht freigegeben')
    return events, warnings
