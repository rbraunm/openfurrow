# SPDX-License-Identifier: Apache-2.0
"""The commands for what a study is held to: instruments, batches of a substance, and the quality assurance unit's inspections."""

from __future__ import annotations

from pathlib import Path

from openfurrow.identity import Actor
from openfurrow.schema.batch import Batch, BatchMovement, MixAnalysis, recoveryPercent
from openfurrow.schema.inspection import Inspection
from openfurrow.schema.instrument import Instrument, ServiceRecord, lastServiced, nextDue
from openfurrow.schema.instrument import ServiceKind
from openfurrow.workspace import Workspace


def _operator(args) -> Workspace:
  return Workspace.open(args.database, Actor.operator("cli"))


def _with(parser, handler, *positional: tuple[str, str]):
  parser.add_argument("database")
  for name, said in positional:
    parser.add_argument(name, help=said)
  parser.set_defaults(handler=handler)
  return parser


def _amount(quantity) -> str:
  return "-" if quantity is None else f"{quantity.value:g} {quantity.unit}"


def addRecordCommands(sub) -> None:
  told = "The JSON a file holds is the JSON the API takes and 'show' prints."

  instrument = sub.add_parser("instrument", help="the instruments a trial is measured with, and what says they were fit to measure with", epilog=told)
  commands = instrument.add_subparsers(dest="instrumentCommand", required=True)
  _with(commands.add_parser("list", help="every instrument, its last calibration and when it is due again"), _instrumentList)
  _with(commands.add_parser("show", help="print an instrument as JSON"), _instrumentShow, ("instrumentCode", ""))
  _with(commands.add_parser("add", help="add an instrument, or change the one of its code"), _instrumentAdd, ("file", "an instrument's JSON"))
  _with(commands.add_parser("delete", help="take an instrument out; one with service records stays"), _instrumentDelete, ("instrumentCode", ""))
  _with(commands.add_parser("service", help="record a calibration, maintenance, an inspection or a repair"), _instrumentService, ("file", "a service record's JSON"))
  services = _with(commands.add_parser("services", help="the service records, the latest first"), _instrumentServices)
  services.add_argument("--instrument", help="one instrument's records only")

  batch = sub.add_parser("batch", help="batches of a test, control or reference substance", epilog=told)
  commands = batch.add_subparsers(dest="batchCommand", required=True)
  listing = _with(commands.add_parser("list", help="every batch with what it was determined to be"), _batchList)
  listing.add_argument("--product", help="one product's batches only")
  _with(commands.add_parser("show", help="print a batch as JSON"), _batchShow, ("product", ""), ("batchCode", ""))
  _with(commands.add_parser("add", help="add a batch of a product in the catalog, or change the one of its lot"), _batchAdd, ("file", "a batch's JSON"))
  _with(commands.add_parser("delete", help="take a batch out; one whose amounts or mixtures are recorded stays"), _batchDelete, ("product", ""), ("batchCode", ""))
  _with(commands.add_parser("movement", help="record an amount received, given out, returned, disposed of, or held back as a reserve sample"),
        _batchMovement, ("file", "a movement's JSON"))
  movements = _with(commands.add_parser("movements", help="where the amounts went, the latest first"), _batchMovements)
  _with(commands.add_parser("analysis", help="record what a mixture made from a batch was found to be"), _batchAnalysis, ("file", "an analysis's JSON"))
  analyses = _with(commands.add_parser("analyses", help="what the mixtures were found to be, the latest first"), _batchAnalyses)
  for parser in (movements, analyses):
    parser.add_argument("--product")
    parser.add_argument("--batch", help="one lot of that product only")
    parser.add_argument("--trial", help="one trial only")

  inspection = sub.add_parser("inspection", help="the quality assurance unit: its inspections and its master schedule", epilog=told)
  commands = inspection.add_subparsers(dest="inspectionCommand", required=True)
  _with(commands.add_parser("list", help="a trial's inspections, the latest first"), _inspectionList, ("trialCode", ""))
  _with(commands.add_parser("add", help="record an inspection; refused for an account that may enter the trial's values"),
        _inspectionAdd, ("file", "an inspection's JSON"))
  _with(commands.add_parser("schedule", help="the master schedule: every study by its test substance"), _masterSchedule)


def _instrumentList(args) -> int:
  workspace = _operator(args)
  found = workspace.instruments()
  for one in found:
    records = workspace.serviceRecords(one.instrumentCode)
    calibrated = lastServiced(records, ServiceKind.calibration)
    print(f"{one.instrumentCode}\t{one.kind.value}\t{one.name}\t{'calibrated ' + calibrated.servicedOn.isoformat() if calibrated else 'never calibrated'}"
          f"\t{'due ' + nextDue(records).isoformat() if nextDue(records) else 'no day set'}{'\tretired' if one.retiredOn else ''}")
  if not found:
    print("(no instruments)")
  return 0


def _instrumentShow(args) -> int:
  print(_operator(args).instrument(args.instrumentCode).model_dump_json(indent=2, exclude_defaults=True))
  return 0


def _instrumentAdd(args) -> int:
  instrument = Instrument.model_validate_json(Path(args.file).read_bytes())
  _operator(args).saveInstrument(instrument)
  print(f"Saved instrument '{instrument.instrumentCode}'")
  return 0


def _instrumentDelete(args) -> int:
  _operator(args).deleteInstrument(args.instrumentCode)
  print(f"Deleted instrument '{args.instrumentCode}'")
  return 0


def _instrumentService(args) -> int:
  written = _operator(args).addServiceRecord(ServiceRecord.model_validate_json(Path(args.file).read_bytes()))
  print(f"Recorded {written.kind.value} {written.recordID} of '{written.instrumentCode}' on {written.servicedOn.isoformat()}")
  return 0


def _instrumentServices(args) -> int:
  found = _operator(args).serviceRecords(args.instrument)
  for one in found:
    print(f"{one.recordID}\t{one.instrumentCode}\t{one.servicedOn.isoformat()}\t{one.kind.value}\t{'routine' if one.routine else 'not routine'}"
          f"\t{one.servicedBy}\t{one.found or '-'}\t{one.done or '-'}\t{one.dueAgainOn.isoformat() if one.dueAgainOn else '-'}")
  if not found:
    print("(no service records)")
  return 0


def _batchList(args) -> int:
  found = _operator(args).batches(args.product)
  for one in found:
    told = one.characterization
    print(f"{one.batchCode}\t{one.product}\t{_amount(told.strength) if told else 'not determined'}"
          f"\t{f'{told.purity:g} %' if told and told.purity is not None else '-'}"
          f"\t{one.stableUntil.isoformat() if one.stableUntil else '-'}\t{one.storedAt or '-'}")
  if not found:
    print("(no batches)")
  return 0


def _batchShow(args) -> int:
  print(_operator(args).batch(args.product, args.batchCode).model_dump_json(indent=2, exclude_defaults=True))
  return 0


def _batchAdd(args) -> int:
  batch = Batch.model_validate_json(Path(args.file).read_bytes())
  _operator(args).saveBatch(batch)
  print(f"Saved batch '{batch.batchCode}' of '{batch.product}'")
  return 0


def _batchDelete(args) -> int:
  _operator(args).deleteBatch(args.product, args.batchCode)
  print(f"Deleted batch '{args.batchCode}' of '{args.product}'")
  return 0


def _batchMovement(args) -> int:
  written = _operator(args).recordMovement(BatchMovement.model_validate_json(Path(args.file).read_bytes()))
  print(f"Recorded {written.kind.value} {written.movementID} of '{written.batchCode}' on {written.happenedOn.isoformat()}: "
        f"{_amount(written.amount)} {'to' if written.kind.value == 'distributed' else 'from'} {written.party}")
  return 0


def _batchMovements(args) -> int:
  found = _operator(args).batchMovements(args.product, args.batch, args.trial)
  for one in found:
    print(f"{one.movementID}\t{one.happenedOn.isoformat()}\t{one.product}\t{one.batchCode}\t{one.kind.value}\t{_amount(one.amount)}"
          f"\t{one.party}\t{one.trialCode or '-'}\t{one.note or '-'}")
  if not found:
    print("(nothing recorded)")
  return 0


def _batchAnalysis(args) -> int:
  written = _operator(args).recordMixAnalysis(MixAnalysis.model_validate_json(Path(args.file).read_bytes()))
  print(f"Recorded analysis {written.analysisID} of a mixture of '{written.batchCode}' for trial '{written.trialCode}' on {written.sampledOn.isoformat()}")
  return 0


def _batchAnalyses(args) -> int:
  found = _operator(args).mixAnalyses(args.product, args.batch, args.trial)
  for one in found:
    recovery = recoveryPercent(one)
    print(f"{one.analysisID}\t{one.sampledOn.isoformat()}\t{one.product}\t{one.batchCode}\t{one.trialCode}\t{one.applicationCode or '-'}"
          f"\t{_amount(one.expected)}\t{_amount(one.found)}\t{f'{recovery:.1f} %' if recovery is not None else '-'}"
          f"\t{f'{one.uniformityPercent:g} %' if one.uniformityPercent is not None else '-'}"
          f"\t{f'{one.stableForHours:g} h' if one.stableForHours is not None else '-'}")
  if not found:
    print("(no analyses)")
  return 0


def _inspectionList(args) -> int:
  found = _operator(args).inspections(args.trialCode)
  for one in found:
    print(f"{one.inspectionID}\t{one.inspectedOn.isoformat()}\t{one.kind.value}\t{one.phase or '-'}\t{one.inspectedBy}"
          f"\t{'departed from the protocol' if one.unauthorizedDeparture else '-'}"
          f"\t{one.reportedToManagementOn.isoformat() if one.reportedToManagementOn else 'not reported'}"
          f"\t{one.reportedToDirectorOn.isoformat() if one.reportedToDirectorOn else 'not reported'}")
  if not found:
    print("(no inspections)")
  return 0


def _inspectionAdd(args) -> int:
  written = _operator(args).recordInspection(Inspection.model_validate_json(Path(args.file).read_bytes()))
  print(f"Recorded inspection {written.inspectionID} of trial '{written.trialCode}' on {written.inspectedOn.isoformat()}")
  return 0


def _masterSchedule(args) -> int:
  found = _operator(args).masterSchedule()
  for one in found:
    print(f"{', '.join(one.substances) or '-'}\t{one.trialCode}\t{one.testSystem}\t{one.status.value}\t{one.sponsor or '-'}"
          f"\t{one.studyDirector or '-'}\t{one.startedOn.isoformat() if one.startedOn else '-'}\t{one.inspections} inspections"
          f"\t{one.unreported} not reported")
  if not found:
    print("(no studies)")
  return 0
