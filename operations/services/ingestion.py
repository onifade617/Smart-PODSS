"""
CSV ingestion of authorized operational records (report section 7, data
ingestion layer: "API/CSV ingestion or controlled manual entry for prototype").

Each dataset is keyed by a natural identifier and upserted. Only columns
present in the file are written, so a partial update (e.g. container_id +
clearance) is possible. Imports are all-or-nothing: if any row fails
validation, nothing is saved and every error is reported.
"""

import csv
import io
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..models import Cargo, Terminal, TerminalStatus, TruckAppointment, Vessel
from . import audit


@dataclass
class Result:
    created: int = 0
    updated: int = 0
    errors: list = field(default_factory=list)

    @property
    def ok(self):
        return not self.errors


def _dt(value):
    try:
        dt = parse_datetime(value.strip())
    except ValueError:
        dt = None
    if dt is None:
        raise ValueError(f"invalid datetime '{value}' (use ISO 8601, e.g. 2026-10-23T14:00)")
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    return dt


def _int(value):
    try:
        n = int(value)
    except ValueError:
        raise ValueError(f"'{value}' is not a whole number")
    if n < 0:
        raise ValueError("must not be negative")
    return n


def _choice(choices):
    valid = {c for c, _ in choices}

    def parse(value):
        v = value.strip().lower()
        if v not in valid:
            raise ValueError(f"'{value}' is not one of: {', '.join(sorted(valid))}")
        return v

    return parse


def _text(value):
    return value.strip()


# dataset -> (model, key column, {column: (model field, parser)}, required-for-create columns)
DATASETS = {
    "terminal_status": {
        "label": "Terminal gate / yard status",
        "model": TerminalStatus,
        "key": None,  # append-only observations
        "fields": {
            "observed_at": ("observed_at", _dt),
            "gate_queue_trucks": ("gate_queue_trucks", _int),
            "gate_lanes_open": ("gate_lanes_open", _int),
            "yard_occupancy_teu": ("yard_occupancy_teu", _int),
            "equipment_available": ("equipment_available", _int),
            "notes": ("notes", _text),
        },
        "required": ["observed_at", "gate_queue_trucks", "gate_lanes_open", "yard_occupancy_teu", "equipment_available"],
    },
    "vessels": {
        "label": "Vessel arrivals",
        "model": Vessel,
        "key": "vessel_ref",
        "fields": {
            "name": ("name", _text),
            "shipping_agent": ("shipping_agent", _text),
            "planned_arrival": ("planned_arrival", _dt),
            "eta": ("eta", _dt),
            "ata": ("ata", _dt),
            "status": ("status", _choice(Vessel.Status.choices)),
        },
        "required": ["name", "planned_arrival"],
    },
    "cargo": {
        "label": "Cargo readiness and clearance",
        "model": Cargo,
        "key": "container_id",
        "fields": {
            "vessel_ref": ("vessel", None),  # resolved specially
            "consignee": ("consignee", _text),
            "size_teu": ("size_teu", _choice([("1", ""), ("2", "")])),
            "priority": ("priority", _choice(Cargo.Priority.choices)),
            "readiness": ("readiness", _choice(Cargo.Readiness.choices)),
            "clearance": ("clearance", _choice(Cargo.Clearance.choices)),
            "ready_at": ("ready_at", _dt),
            "exited_at": ("exited_at", _dt),
        },
        "required": [],
    },
    "appointments": {
        "label": "Truck appointments and gate events",
        "model": TruckAppointment,
        "key": "reference",
        "fields": {
            "container_id": ("cargo", None),  # resolved specially
            "truck_plate": ("truck_plate", _text),
            "haulier": ("haulier", _text),
            "window_start": ("window_start", _dt),
            "window_end": ("window_end", _dt),
            "status": ("status", _choice(TruckAppointment.Status.choices)),
            "arrived_at": ("arrived_at", _dt),
            "gate_in_at": ("gate_in_at", _dt),
            "gate_out_at": ("gate_out_at", _dt),
        },
        "required": ["truck_plate", "window_start", "window_end"],
    },
}


def template_header(dataset):
    spec = DATASETS[dataset]
    cols = ["terminal_code"] + ([spec["key"]] if spec["key"] else []) + list(spec["fields"])
    return ",".join(cols)


def _resolve_relation(column, value, terminal):
    if column == "vessel_ref":
        obj = Vessel.objects.filter(vessel_ref=value).first()
        if obj is None:
            raise ValueError(f"unknown vessel_ref '{value}'")
        return obj
    if column == "container_id":
        obj = Cargo.objects.filter(container_id=value).first()
        if obj is None:
            raise ValueError(f"unknown container_id '{value}'")
        return obj
    raise KeyError(column)


def import_csv(dataset, fileobj, source, user=None):
    spec = DATASETS[dataset]
    model, key = spec["model"], spec["key"]
    text = fileobj.read()
    if isinstance(text, bytes):
        text = text.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    result = Result()

    header = [h.strip() for h in (reader.fieldnames or [])]
    reader.fieldnames = header
    missing_cols = [c for c in ["terminal_code"] + ([key] if key else []) if c not in header]
    if missing_cols:
        result.errors.append(f"Missing required column(s): {', '.join(missing_cols)}")
        return result
    unknown = [c for c in header if c not in spec["fields"] and c not in ("terminal_code", key)]
    if unknown:
        result.errors.append(f"Unknown column(s): {', '.join(unknown)}. Expected: {template_header(dataset)}")
        return result

    terminals = {t.code: t for t in Terminal.objects.all()}
    now = timezone.now()
    pending = []
    seen_keys = set()

    for lineno, row in enumerate(reader, start=2):
        row_errors = []
        code = (row.get("terminal_code") or "").strip()
        terminal = terminals.get(code)
        if terminal is None:
            row_errors.append(f"unknown terminal_code '{code}'")

        values = {}
        for column, (field_name, parser) in spec["fields"].items():
            raw = (row.get(column) or "").strip()
            if column not in header or raw == "":
                continue
            try:
                values[field_name] = _resolve_relation(column, raw, terminal) if parser is None else parser(raw)
            except ValueError as exc:
                row_errors.append(f"{column}: {exc}")
        if "size_teu" in values:
            values["size_teu"] = int(values["size_teu"])

        instance = None
        if key:
            key_value = (row.get(key) or "").strip()
            if not key_value:
                row_errors.append(f"{key} is required")
            elif key_value in seen_keys:
                row_errors.append(f"duplicate {key} '{key_value}' in file")
            else:
                seen_keys.add(key_value)
                instance = model.objects.filter(**{key: key_value}).first()

        if instance is None:
            needed = [c for c in spec["required"] if spec["fields"][c][0] not in values]
            if needed:
                row_errors.append(f"new record needs: {', '.join(needed)}")

        if row_errors:
            result.errors.append(f"Row {lineno}: " + "; ".join(row_errors))
            continue

        if instance is None:
            instance = model(terminal=terminal, source=source, **({key: key_value} if key else {}))
            is_new = True
        else:
            if instance.terminal_id != terminal.pk:
                result.errors.append(f"Row {lineno}: {key} '{key_value}' belongs to another terminal")
                continue
            is_new = False
        for name, value in values.items():
            setattr(instance, name, value)
        instance.source = source
        instance.last_updated = now
        try:
            instance.full_clean(exclude=["source", "terminal", "cargo", "vessel"], validate_unique=is_new)
        except ValidationError as exc:
            result.errors.append(f"Row {lineno}: " + "; ".join(
                f"{k}: {' '.join(v)}" for k, v in exc.message_dict.items()))
            continue
        pending.append((instance, is_new))

    if result.errors:
        return result

    with transaction.atomic():
        for instance, is_new in pending:
            instance.save()
            if is_new:
                result.created += 1
            else:
                result.updated += 1
        audit.record("data.import", user=user, dataset=dataset, source=source.name,
                     created=result.created, updated=result.updated)
    return result
