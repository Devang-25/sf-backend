import base64
import binascii
import re
from collections.abc import Callable
from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, EmailStr, Field, computed_field, field_validator

from app.models import AddressType

# A contact photo travels as a `data:` URL so a client can bind it straight to an
# <img src>. Only raster formats a browser renders inline are allowed — notably
# not SVG, which can carry script and would execute if ever rendered inline.
PHOTO_MIME_TYPES = ("image/png", "image/jpeg", "image/webp")

# Sized for an avatar, not for a photograph. The only writer downscales to a
# 512px longest edge before encoding, which lands around 40 KB; this leaves ample
# headroom while keeping a full page of contacts a sane response size.
MAX_PHOTO_BYTES = 262_144  # 256 KiB decoded

_PHOTO_DATA_URL = re.compile(
    r"^data:(?P<mime>image/(?:png|jpeg|webp));base64,(?P<payload>[A-Za-z0-9+/]+={0,2})$"
)


def _is_webp(data: bytes) -> bool:
    # `RIFF` alone is not enough — WAV and AVI are RIFF containers too. What
    # identifies a WebP is the `WEBP` FourCC at bytes 8-11, after the 4-byte
    # size field. https://developers.google.com/speed/webp/docs/riff_container
    return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"


# Content checks, so a caller cannot label a payload `image/png` and have
# something else stored under that MIME type.
_CONTENT_CHECKS: dict[str, Callable[[bytes], bool]] = {
    "image/png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
    "image/webp": _is_webp,
}

# A 1x1 transparent PNG — small enough to keep the OpenAPI examples readable while
# still being a genuinely valid value.
_EXAMPLE_PHOTO = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAA"
    "DUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)

PHOTO_DESCRIPTION = (
    "Profile picture as a base64 `data:` URL, e.g. `data:image/png;base64,iVBORw0…`. "
    f"Allowed types: {', '.join(PHOTO_MIME_TYPES)}. Maximum {MAX_PHOTO_BYTES // 1024} KiB "
    "once decoded. Omit or send `null` for no photo — clients fall back to initials."
)


def validate_photo_data_url(value: str | None) -> str | None:
    """Shared by every schema that accepts a photo. Returns the value unchanged."""
    if value is None:
        return None

    match = _PHOTO_DATA_URL.match(value)
    if match is None:
        raise ValueError(
            "photo must be a base64 data URL of type " + ", ".join(PHOTO_MIME_TYPES)
        )

    try:
        decoded = base64.b64decode(match.group("payload"), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("photo is not valid base64") from exc

    if not decoded:
        raise ValueError("photo is empty")

    if len(decoded) > MAX_PHOTO_BYTES:
        raise ValueError(f"photo must be {MAX_PHOTO_BYTES // 1024} KiB or smaller once decoded")

    mime = match.group("mime")
    if not _CONTENT_CHECKS[mime](decoded):
        raise ValueError(f"photo content does not look like a valid {mime} image")

    return value


class AddressBase(BaseModel):
    """The parts of a postal address, plus what the address is for."""

    model_config = ConfigDict(extra="forbid")

    type: AddressType = Field(
        default=AddressType.HOME,
        description="What this address is for. One of `Home`, `Work`, or `Other`.",
        examples=[AddressType.WORK],
    )
    street: str | None = Field(
        default=None,
        max_length=300,
        description="Street address, including unit or suite.",
        examples=["1 Market St, Suite 400"],
    )
    city: str | None = Field(default=None, max_length=120, description="City or locality.", examples=["San Francisco"])
    state: str | None = Field(
        default=None, max_length=120, description="State, province, or region.", examples=["CA"]
    )
    postal_code: str | None = Field(
        default=None, max_length=20, description="Postal or ZIP code.", examples=["94105"]
    )
    country: str | None = Field(default=None, max_length=120, description="Country name.", examples=["USA"])


class AddressWrite(AddressBase):
    """
    One address inside a contact create or replace body.

    Include `id` to keep an existing address (it is updated in place, preserving
    its identity and `created_at`). Omit `id` to add a new one. Any address the
    contact currently has that is *not* listed is deleted.
    """

    id: int | None = Field(
        default=None,
        ge=1,
        description="Id of an existing address on this contact to update. Omit to create a new one.",
        examples=[1],
    )


class AddressRead(AddressBase):
    """A stored address."""

    model_config = ConfigDict(from_attributes=True)

    id: int = Field(description="Server-assigned identifier.", examples=[1])

    @computed_field(
        description="The address on one line, skipping the parts that are not set.",
        examples=["1 Market St, Suite 400, San Francisco, CA 94105, USA"],
    )
    @property
    def formatted(self) -> str:
        region = " ".join(part for part in (self.state, self.postal_code) if part)
        parts = [self.street, self.city, region or None, self.country]
        return ", ".join(part for part in parts if part and part.strip())


class ContactBase(BaseModel):
    """Fields shared by every contact request and response."""

    # Unknown keys are refused rather than dropped. The flat address fields used
    # to live here, so a client still sending `city` would otherwise get a 200
    # and silently lose the data it thought it saved.
    model_config = ConfigDict(extra="forbid")

    first_name: str = Field(
        min_length=1,
        max_length=100,
        description="Given name. Required, must not be blank.",
        examples=["Ada"],
    )
    last_name: str = Field(
        min_length=1,
        max_length=100,
        description="Family name. Required, must not be blank.",
        examples=["Lovelace"],
    )
    email: EmailStr = Field(
        max_length=320,
        description=(
            "Primary email address. Required and unique across all contacts; "
            "compared case-insensitively and stored lowercased."
        ),
        examples=["ada@example.com"],
    )
    phone: str | None = Field(
        default=None,
        max_length=40,
        description="Phone number. Stored verbatim — any format is accepted.",
        examples=["+1-415-555-0101"],
    )
    company: str | None = Field(
        default=None,
        max_length=200,
        description="Employer or organisation name.",
        examples=["Analytical Engines"],
    )
    job_title: str | None = Field(
        default=None,
        max_length=200,
        description="Role held at the company.",
        examples=["Mathematician"],
    )
    notes: str | None = Field(
        default=None,
        description="Free-form notes about the contact. No length limit.",
        examples=["Met at the SF hackathon."],
    )
    photo: str | None = Field(default=None, description=PHOTO_DESCRIPTION, examples=[_EXAMPLE_PHOTO])

    @field_validator("photo")
    @classmethod
    def _check_photo(cls, value: str | None) -> str | None:
        return validate_photo_data_url(value)


_FULL_EXAMPLE = {
    "first_name": "Ada",
    "last_name": "Lovelace",
    "email": "ada@example.com",
    "phone": "+1-415-555-0101",
    "company": "Analytical Engines",
    "job_title": "Mathematician",
    "addresses": [
        {
            "type": "Work",
            "street": "1 Market St, Suite 400",
            "city": "San Francisco",
            "state": "CA",
            "postal_code": "94105",
            "country": "USA",
        }
    ],
    "notes": "Met at the SF hackathon.",
    "photo": _EXAMPLE_PHOTO,
}
_MINIMAL_EXAMPLE = {"first_name": "Grace", "last_name": "Hopper", "email": "grace@example.com"}


class ContactCreate(ContactBase):
    """Body of `POST /api/v1/contacts`. Only the two names and email are required."""

    model_config = ConfigDict(json_schema_extra={"examples": [_FULL_EXAMPLE, _MINIMAL_EXAMPLE]})

    addresses: list[AddressWrite] = Field(
        default_factory=list,
        description="Addresses to create with the contact. A contact may have any number.",
    )


class ContactReplace(ContactBase):
    """
    Body of `PUT /api/v1/contacts/{contact_id}`.

    This is a full replacement: any optional field you omit is set back to `null`.
    Use `PATCH` if you only want to change some fields.
    """

    model_config = ConfigDict(json_schema_extra={"examples": [_FULL_EXAMPLE]})

    addresses: list[AddressWrite] = Field(
        default_factory=list,
        description=(
            "The contact's complete set of addresses after this call. Entries with "
            "an `id` are updated in place; entries without one are created; any "
            "address not listed is deleted."
        ),
    )


class ContactUpdate(BaseModel):
    """
    Body of `PATCH /api/v1/contacts/{contact_id}`.

    Every field is optional. Only the fields actually present in the request are
    written; omitted fields keep their current value. Sending an explicit `null`
    clears that field.
    """

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [{"phone": "+1-415-555-0199", "job_title": "Chief Engineer"}]},
    )

    first_name: str | None = Field(default=None, min_length=1, max_length=100, description="New given name.")
    last_name: str | None = Field(default=None, min_length=1, max_length=100, description="New family name.")
    email: EmailStr | None = Field(
        default=None,
        max_length=320,
        description="New email address. Must not belong to another contact.",
    )
    phone: str | None = Field(default=None, max_length=40, description="New phone number.")
    company: str | None = Field(default=None, max_length=200, description="New company.")
    job_title: str | None = Field(default=None, max_length=200, description="New job title.")
    addresses: list[AddressWrite] | None = Field(
        default=None,
        description=(
            "Replaces the contact's whole set of addresses, using the same rules as "
            "`PUT`. Omit the key entirely to leave the existing addresses untouched; "
            "send `[]` to remove them all."
        ),
    )
    notes: str | None = Field(default=None, description="New notes; replaces the existing text.")
    photo: str | None = Field(default=None, description=f"New photo. {PHOTO_DESCRIPTION}")

    @field_validator("photo")
    @classmethod
    def _check_photo(cls, value: str | None) -> str | None:
        return validate_photo_data_url(value)


class ContactRead(ContactBase):
    """A stored contact, as returned by every contact endpoint."""

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    **_FULL_EXAMPLE,
                    "id": 1,
                    "full_name": "Ada Lovelace",
                    "created_at": "2026-08-19T16:22:58.189507Z",
                    "updated_at": "2026-08-19T16:22:58.189511Z",
                }
            ]
        },
    )

    id: int = Field(description="Server-assigned identifier.", examples=[1])
    addresses: list[AddressRead] = Field(
        default_factory=list,
        description="Every address on this contact, oldest first.",
    )
    created_at: datetime = Field(
        description="UTC timestamp of when the contact was created.",
        examples=["2026-08-19T16:22:58.189507Z"],
    )
    updated_at: datetime = Field(
        description="UTC timestamp of the last modification.",
        examples=["2026-08-19T16:22:58.189511Z"],
    )

    @field_validator("created_at", "updated_at")
    @classmethod
    def _as_utc(cls, value: datetime) -> datetime:
        # SQLite discards tzinfo on write; the stored values are UTC, so label
        # them as such rather than emitting an ambiguous naive timestamp.
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value

    @computed_field(description="Convenience concatenation of first and last name.", examples=["Ada Lovelace"])
    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @computed_field(
        description=(
            "The first address that renders to a non-empty string, on one line, or "
            "`null` when the contact has none that do. An address with every part "
            "unset is skipped rather than surfacing as an empty string, so this is "
            "always either something displayable or nothing. Derived from "
            "`addresses` for list views — never stored, so it cannot disagree with "
            "the addresses themselves."
        ),
        examples=["1 Market St, Suite 400, San Francisco, CA 94105, USA"],
    )
    @property
    def primary_address(self) -> str | None:
        for address in self.addresses:
            if address.formatted:
                return address.formatted
        return None


class ContactPage(BaseModel):
    """One page of contacts plus the totals a client needs to paginate."""

    items: list[ContactRead] = Field(description="Contacts on this page, ordered by the requested sort.")
    total: int = Field(
        description="Total contacts matching the query, ignoring `limit` and `offset`.",
        examples=[42],
    )
    limit: int = Field(description="Page size that was applied.", examples=[50])
    offset: int = Field(description="Number of records skipped.", examples=[0])


class HealthResponse(BaseModel):
    """Result of the liveness probe."""

    status: str = Field(description="Always `ok` when the service can serve traffic.", examples=["ok"])
    database: str = Field(description="Active SQLAlchemy dialect.", examples=["sqlite"])
    contacts: int = Field(description="Number of contacts currently stored.", examples=[3])


class RootResponse(BaseModel):
    """Discovery document listing the API's entry points."""

    name: str = Field(description="Human-readable service name.", examples=["Contacts API"])
    version: str = Field(description="Service version.", examples=["0.1.0"])
    docs: str = Field(description="Path to the Swagger UI.", examples=["/docs"])
    redoc: str = Field(description="Path to the ReDoc UI.", examples=["/redoc"])
    openapi: str = Field(description="Path to the OpenAPI 3.1 document.", examples=["/openapi.json"])
    contacts: str = Field(description="Base path of the contacts collection.", examples=["/api/v1/contacts"])
    health: str = Field(description="Path to the liveness probe.", examples=["/health"])


class ErrorResponse(BaseModel):
    """Shape of every non-validation error returned by the API."""

    detail: str = Field(
        description="Human-readable explanation of the failure.",
        examples=["Contact 42 not found"],
    )
