"""
tests/explorer/kml_files.py — small KML documents for the explorer's tests.

``MY_MAPS_KML`` is laid out as Google My Maps exports a drawn line: styles,
a folder, a pin, then the line with a height of 0 at every point.
``LINKED_KML`` is its "keep data up to date" export, a link and no line.
``kml`` wraps any placemarks in a document.
"""

from __future__ import annotations


def kml(body: str) -> bytes:
    """Return a KML 2.2 document around ``body``.

    Args:
        body: The document's inner XML.

    Returns:
        The bytes.

    """
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<kml xmlns="http://www.opengis.net/kml/2.2" '
        'xmlns:gx="http://www.google.com/kml/ext/2.2">'
        f"<Document><name>Map</name>{body}</Document></kml>"
    ).encode()


MY_MAPS_KML = kml(
    """<Style id="line"><LineStyle><width>5</width></LineStyle></Style>
    <Folder><name>Layer</name>
      <Placemark><name>Hut</name>
        <Point><coordinates>7.0,46.0,0</coordinates></Point></Placemark>
      <Placemark><name>Haute Route &amp; back</name>
        <LineString><tessellate>1</tessellate><coordinates>
          7.0,46.00,0
          7.0,46.01,0
          7.0,46.02,0
        </coordinates></LineString></Placemark>
    </Folder>"""
)

LINKED_KML = kml(
    "<NetworkLink><name>Map</name><Link>"
    "<href>https://www.google.com/maps/d/kml?mid=1</href></Link></NetworkLink>"
)
