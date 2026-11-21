# Météo-France BRA archive fixtures (SNOW-1538)

Real files from Météo-France's open-data BRA archive on data.gouv.fr,
for the archive tests in `tests/ingest/sources/test_meteofrance.py` and
`tests/ingest/test_runs.py`.

| File | What it is |
| --- | --- |
| `Vanoise_20261112160200.xml` | Vanoise (massif 10), the afternoon issue of 12 Nov 2026, covering 13 Nov |
| `Vanoise_20261112192300.xml` | Vanoise, the evening issue of the same day, covering 13 Nov |
| `Aravis_20261112155500.xml` | Aravis (massif 2), the afternoon issue of 12 Nov 2026, covering 13 Nov |
| `Champsaur_20261107084400.xml` | Champsaur (massif 19), the 08:44 morning refresh of 7 Nov 2026, covering 7 Nov itself, so filed under its own covered day |
| `listing-2026-11-12.xml` | The bucket's ListObjectsV2 answer for `data/BULLETIN/BRA/2026/11/12/`, trimmed to Aravis, Aspe Ossau and Vanoise |
| `listing-2026-11-12-page-1.xml`, `-page-2.xml` | The same twelve keys split over two pages with a continuation token, for the pagination test |

The XML files are byte-for-byte what
`https://files.data.gouv.fr/meteofrance/data/BULLETIN/BRA/2026/11/12/xml/<name>`
served, less trailing whitespace on a line and plus a final newline
(the pre-commit hooks). The listing was fetched from
`https://meteofrance.s3.sbg.io.cloud.ovh.net/?list-type=2&prefix=data/BULLETIN/BRA/2026/11/12/`
on 21 Nov 2026; the paginated pair is crafted from it (its token is made up).
