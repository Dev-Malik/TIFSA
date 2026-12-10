"""Plain records passed between the layers. Fields mirror the columns in create_tables.sql."""
from dataclasses import dataclass
from typing import Optional


@dataclass
class FloodEvent:
    name: str
    start_date: str
    end_date: Optional[str] = None
    description: Optional[str] = None
    id: Optional[int] = None


@dataclass
class Location:
    name: str
    country: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    id: Optional[int] = None


@dataclass
class AffectedArea:
    name: str
    location_id: int
    area_type: Optional[str] = None
    description: Optional[str] = None
    id: Optional[int] = None


@dataclass
class AreaEntry:
    """One affected area as entered on a form: the area, its location and its Affects attributes."""
    name: str
    location_name: str
    country: str
    area_type: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    flooded_from: Optional[str] = None
    flooded_until: Optional[str] = None
    severity: Optional[str] = None


@dataclass
class Cause:
    cause_type: str
    description: Optional[str] = None
    id: Optional[int] = None


@dataclass
class Impact:
    name: str
    description: Optional[str] = None
    id: Optional[int] = None


@dataclass
class EmergencyResponse:
    response_type: str
    description: Optional[str] = None
    id: Optional[int] = None


@dataclass
class AssistanceProvider:
    name: str
    provider_type: Optional[str] = None
    id: Optional[int] = None


@dataclass
class Source:
    name: str
    source_type: Optional[str] = None
    url: Optional[str] = None
    id: Optional[int] = None


@dataclass
class CommonConcept:
    label: str
    description: Optional[str] = None
    id: Optional[int] = None


@dataclass
class Term:
    label: str
    common_concept_id: Optional[int] = None
    id: Optional[int] = None


@dataclass
class Report:
    flood_event_id: int
    source_id: int
    term_id: int
    impact_id: int
    affected_area_id: int
    report_date: str
    quantity: Optional[float] = None
    unit: Optional[str] = None
    description: Optional[str] = None
    id: Optional[int] = None
