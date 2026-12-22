# Test fixtures

The published data are in `openfurrow/validation/data`.

## fieldBookDatabaseExport.csv

A Field Book database (long) format data export for the Field Book ingest test. One row per observation for a 4-treatment, 3-block trial: YIELD (numeric)
for all 12 plots and SEV (ordinal) for the first 3. The row layout matches Field
Book's database export exactly -- entry attribute columns (`plotNumber, block,
treatment`) followed by `trait, value, timestamp, person, location, number,
attached_photo, attached_video, attached_audio, device_name`.

- Source: OpenFurrow-authored, not vendored. Field Book is GPL-2.0, so we do not
  commit its shipped samples; this file is our own, written to conform to the
  documented format. It exists to pin the ingest column mapping (unique-id -> plot,
  `trait` -> assessmentCode, `value` -> value; provenance columns ignored).
- Known answer: 15 observations -- YIELD value equal to the plot number for the 12
  plots (101-104, 201-204, 301-304), and SEV low, moderate, high for plots 101,
  102, 103. Plot numbers are block*100 + position, per the RCBD layout.

## factorialEfficacyTrial.json

A trial file (a trial package) written for the suite, not taken from a source: a two-factor
randomized complete block trial (fungicide by nitrogen, four combinations, three blocks,
imbricated untreated checks, block 1 in treatment order) with every part of the record the
trial form does not hold -- site details and plot dimensions, a target, planting, soil, two
days of weather, two applications, product lines with active substances, ratings with a
transform, and assessments with subsamples and Henderson-Tilton percent control. It holds
no observations and no number is analysed from it. `testRecordThroughPages.py` sets the
same trial up on the pages and requires the same exported document, byte for byte, and the
same content hash.

## miappeFields.csv

The names and cardinalities of the fields of MIAPPE 1.2, taken from the checklist's table
of its data model (https://github.com/MIAPPE/MIAPPE, tag v1.2); its definitions and
examples, which are CC BY-SA 4.0, are not copied. `testMIAPPE.py` requires the columns of the export to be these.

## brapi21.json

The query parameters, search fields and answers of the BrAPI 2.1 calls OpenFurrow serves, taken from the
specification's OpenAPI document (`Specification/Generated/brapi_openapi.json`, https://github.com/plantbreeding/BrAPI,
branch brapi-V2.1, MIT licence, Copyright (c) 2021 BrAPI) with its descriptions and examples left out.

## stores/version24.sql

A store of version 24 as SQL, with two trials, an account, a hold, a deviation and a changed value, all invented. The
upgrade tests bring it to the present version.
