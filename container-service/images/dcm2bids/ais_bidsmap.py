"""Series-description -> BIDS-name resolution for the AIS dcm2bids image.

Runs under the converter's Python 2.7 and under Python 3 (unit tests).

A BIDS map entry is matched exactly (case-insensitively) unless it carries
"match": "regex". Regex entries must match the WHOLE series description, so a
pattern for "..._TR2000" never swallows "..._TR2000_invPE" or a "_RR"/"_PR"
rerun. Capture groups can be used in "bidsname" (e.g. "task-\\1_run-\\2_bold").
Exact entries win over patterns; patterns are tried in map order.

"image_type" restricts an entry to scans whose DICOM ImageType has that value,
e.g. "M" or "P" for the magnitude and phase series of one acquisition, which
share a series description.
"""
import collections
import re

# Order in which BIDS requires these entities to appear in a file name.
ENTITIES = ['sub', 'ses', 'task', 'acq', 'ce', 'rec', 'dir', 'run', 'mod', 'echo', 'flip', 'inv', 'mt', 'part', 'chunk']


def subject_label(label):
    """BIDS labels are alphanumeric only; XNAT labels often contain '_'."""
    cleaned = re.sub(r'[^A-Za-z0-9]', '', label)
    if not cleaned:
        raise ValueError('Subject label %r has no alphanumeric characters' % label)
    return cleaned


def entities(name):
    return dict(part.split('-', 1) for part in name.split('_')[:-1] if '-' in part)


def insert_entity(name, key, value):
    """Add key-value to a BIDS name at the position BIDS requires."""
    parts = name.split('_')
    rank = ENTITIES.index(key)
    position = 0
    for i, part in enumerate(parts[:-1]):
        other = part.split('-', 1)[0]
        if other in ENTITIES and ENTITIES.index(other) < rank:
            position = i + 1
    parts.insert(position, '%s-%s' % (key, value))
    return '_'.join(parts)


def compile_map(entries):
    exact, patterns = [], []
    for entry in entries:
        if 'series_description' not in entry or 'bidsname' not in entry:
            continue
        image_type = entry.get('image_type', '').upper()
        if entry.get('match') == 'regex':
            regex = re.compile(r'(?:%s)\Z' % entry['series_description'], re.IGNORECASE)
            patterns.append((regex, image_type, entry['bidsname']))
        else:
            # Later (project) entries override earlier (site) ones.
            exact.insert(0, (entry['series_description'].lower(), image_type, entry['bidsname']))
    return exact, patterns


def resolve(description, image_type, compiled):
    exact, patterns = compiled
    # XNAT returns ImageType with single or doubled backslashes.
    present = set(value for value in (image_type or '').upper().split('\\') if value)
    for literal, wanted, bidsname in exact:
        if description.lower() == literal and (not wanted or wanted in present):
            return bidsname
    for regex, wanted, bidsname in patterns:
        match = regex.match(description)
        if match and (not wanted or wanted in present):
            return match.expand(bidsname)
    return None


def assign_names(descriptions, entries, image_types=None):
    """Return (names, problems), both aligned with the scan order given.

    names[i] is None when scan i must not be converted; problems[i] says why.
    Repeats of a name get run-01, run-02, ... in scan order. A repeat of a name
    that already states its run is ambiguous (which one is the real run 3?), so
    none of them is converted rather than mislabelling data.
    """
    compiled = compile_map(entries)
    image_types = image_types or [''] * len(descriptions)
    resolved = [resolve(d, t, compiled) for d, t in zip(descriptions, image_types)]
    totals = collections.Counter(n for n in resolved if n is not None)
    seen = collections.Counter()
    names, problems = [], []
    for name in resolved:
        problem = None
        if name is None:
            problem = 'not found in BIDSMAP'
        elif totals[name] > 1:
            if 'run' in entities(name):
                problem = '%d scans map to %s; map or relabel them individually' % (totals[name], name)
                name = None
            else:
                seen[name] += 1
                name = insert_entity(name, 'run', '%02d' % seen[name])
        names.append(name)
        problems.append(problem)
    return names, problems


def output_names(bidsname, images, sidecars):
    """Map each file stem dcm2niix wrote for one scan to its final BIDS name.

    dcm2niix appends its own suffixes (_e1, _ph, a, ...). Echoes are numbered
    from the sidecar's EchoNumber: sorting by file name puts _e10 before _e2.
    """
    if not images or set(images) != set(sidecars):
        raise ValueError('dcm2niix wrote images %s but sidecars %s' % (sorted(images), sorted(sidecars)))
    if len(sidecars) == 1:
        return dict((stem, bidsname) for stem in sidecars)
    echoes = dict((stem, sidecar.get('EchoNumber')) for stem, sidecar in sidecars.items())
    if None in echoes.values() or len(set(echoes.values())) != len(echoes):
        raise ValueError('dcm2niix wrote %d images that are not separate echoes: %s' % (len(echoes), ', '.join(sorted(echoes))))
    width = len(str(max(echoes.values())))
    return dict((stem, insert_entity(bidsname, 'echo', '%0*d' % (width, echo))) for stem, echo in echoes.items())


def complete_sidecar(name, sidecar):
    """Add fields BIDS requires but dcm2niix cannot know. True if changed."""
    found = entities(name)
    required = {}
    if 'task' in found:
        required['TaskName'] = found['task']
    if found.get('part') == 'phase':
        required['Units'] = 'arbitrary'
    missing = [key for key in sorted(required) if key not in sidecar]
    for key in missing:
        sidecar[key] = required[key]
    return bool(missing)


def upload_address(host, get):
    """The https address of a server that redirects http requests there.

    XNAT hands its containers its http address. A proxy may answer an upload
    with the redirect and close the connection before the file has been sent,
    so the redirect is resolved once, before anything is uploaded.
    """
    if not host.startswith('http://'):
        return host
    secure = 'https://' + host[len('http://'):]
    try:
        location = get(host + '/').headers.get('Location', '')
    except IOError as error:  # includes every requests exception
        print('Could not check %s for a redirect: %s' % (host, error))
        return host
    return secure if location == secure or location.startswith(secure + '/') else host
