---
name: reload-meteofrance-from-xml
description: Reload the 2025/26 Météo-France season from BRA XML, purge PDF-scraped rows — reload_meteofrance_from_xml, purge_pdf_meteofrance_bulletins
status: current
last-reviewed: 2026-11-21
---

# Reload the Météo-France season from XML

The 2025/26 French season (4 November 2025 to 22 May 2026) was loaded from
BRA PDFs scraped offline. Each of those bulletins carries
`customData.MF.source_file`, the PDF it came from
(`SourceBulletin.objects.pdf_derived`). Since SNOW-1538 the pipeline reads a
past day from the BRA archive's XML on data.gouv.fr, the document the live
API serves, so SNOW-1539 reloads the season from it and deletes the scraped
rows.

It is load first, purge second, as
[`meteofrance-archive-replace-not-merge`](../decisions/meteofrance-archive-replace-not-merge.md)
sets out: the XML rows land beside the PDF rows under other ids, and a PDF
row is deleted only once its XML sibling is held. An interruption at any
point leaves duplicates, never a gap.

Run it once per environment, staging first.

## Where to run it

- **Staging** — from a Render shell on the web service. Staging has no task
  worker (`ImmediateBackend`), so each task runs inline in the shell, and the
  ops MCP server refuses to start a command there. The reload takes about
  half a minute a day, roughly two hours for the season; run it under
  `nohup` or in a shell that stays open. Set `SNOWDESK_OPERATOR=<your name>`
  first, so the command run register says who ran it.
- **Production** — from Snowdesk Ops, the ops MCP server's `run_command`,
  and only with Hugo's go-ahead. Both commands are `mcp_runnable`: with
  `commit: true` each enqueues its tasks on `db_worker` and returns, and
  `get_command_task` follows the run to its register row.

## Steps

1. **Reload, dry run.** `reload_meteofrance_from_xml`

   Reports the days it would enqueue (200) and the French rows held in the
   window: `pdf_rows` from PDFs and `xml_rows` from XML. Before the reload,
   `xml_rows` is what earlier fetches already read from the XML; note both
   numbers.

2. **Reload.** `reload_meteofrance_from_xml --commit`

   One `load_meteofrance_day_task` per day, newest first, paced five seconds
   apart on the archive. Each runs `run_meteofrance_pipeline(day, day)` and
   fails when the run failed or counted a failed record; a run that failed
   outright backs every later task off the archive for five minutes. On
   staging the command exits non-zero if any day failed. On production read
   the failures from the PipelineRun admin (`triggered_by` is
   `reload_meteofrance_from_xml`) or from the task results.

   A failed day is reloaded by running step 2 again: a day already held is
   listed but its files are not fetched again.

   One day fails every time: **5 December 2025**. Météo-France's Queyras
   issue of 4 December (`Queyras_20251204162000.xml`) carries
   `RISQUE1="-1"`, which the translator refuses. The day's other massifs are
   stored; Queyras's PDF row for that day stays unpaired at step 4 and is
   kept. Expect the command to report that one failure.

3. **Check the counts.** Run step 1 again.

   `xml_rows` should now be about one per massif per day, 35 a day, with
   more where Météo-France issued a morning refresh. Compare with
   `apps/bulletins/local_mirrors/meteofrance_archive.ndjson`, which
   `scripts/fetch_meteofrance_archive.py` builds from the same archive:
   `xml_rows` should match its line count, give or take an issue the
   archive changed since. `pdf_rows` is unchanged.

4. **Purge, dry run.** `purge_pdf_meteofrance_bulletins`

   Walks the PDF rows and reports how many are **paired** with an XML sibling
   (same region code and target day, no `source_file`, published within 15
   minutes, applied as a `Bulletin`), how many have **no sibling**, and how
   many paired ones a `BulletinShare` points at. A row with no sibling is
   kept: reload its day (step 2) and run the dry run again. A handful may
   stay unpaired where the archive holds no XML for an issue the PDFs had;
   those rows are the only copy of that issue and are meant to stay.

5. **Purge.** `purge_pdf_meteofrance_bulletins --commit`

   One `purge_pdf_bulletin_task` per paired row. Each, in one transaction,
   deletes the `SourceBulletin` and its `Bulletin` and recomputes the
   `RegionDayRating` and `SourceDayRating` of every (region, day) it
   governed, so the day's rating comes from the XML bulletin.

   `--commit` refuses while a paired bulletin is shared. A share keeps its
   region and day, so its page still opens; deleting the bulletin only nulls
   its link. If that is acceptable, run
   `purge_pdf_meteofrance_bulletins --commit --allow-orphaned-shares`.

   Run step 4 again afterwards: `paired` should be 0.

## Afterwards

Both commands are one-offs. Once production has run them, delete them with
`meteofrance_xml_reload.py` and `SourceBulletinQuerySet.pdf_derived`, as
SNOW-1396 set the rule for spent commands.

## Regenerate the committed archive

`apps/bulletins/local_mirrors/meteofrance_archive.ndjson` (the golden week
and the alert replay read it) is built from the same XML archive:

```bash
uv run python scripts/fetch_meteofrance_archive.py --allow-failures
```

It walks the season day by day through `apps.ingest.public.fetch_bulletins`,
keeps the configured massifs' bulletins covering each day and writes one bare
CAAML bulletin per line, sorted by `validTime.startTime`. A day that meets a
failed listing, file or translation is walked again, up to three times; a
failure that lasts stops the write unless `--allow-failures` is passed, which
the Queyras issue above needs. Allow about 90 minutes.
`tests/bulletins/test_meteofrance_archive_integrity.py` is the review of the
result.
