from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import Address, Contact
from app.schemas import AddressWrite, ContactCreate, ContactReplace, ContactUpdate

SORTABLE_FIELDS = ("id", "first_name", "last_name", "email", "company", "created_at", "updated_at")


def _normalize_email(email: str) -> str:
    return email.strip().lower()


class AddressWriteError(ValueError):
    """A write supplied an address list the server will not act on."""


class UnknownAddressError(AddressWriteError):
    """A write referenced an address id that does not belong to this contact."""

    def __init__(self, address_id: int) -> None:
        super().__init__(f"Address {address_id} does not belong to this contact")
        self.address_id = address_id


class DuplicateAddressError(AddressWriteError):
    """A write listed the same address id more than once."""

    def __init__(self, address_id: int) -> None:
        super().__init__(f"Address {address_id} is listed more than once")
        self.address_id = address_id


class UnexpectedAddressIdError(AddressWriteError):
    """A create supplied an address id, which cannot refer to anything yet."""

    def __init__(self, address_id: int) -> None:
        super().__init__(
            f"Address {address_id} cannot be set when creating a contact; "
            "omit `id` to create an address"
        )
        self.address_id = address_id


def _sync_addresses(contact: Contact, payloads: list[AddressWrite]) -> None:
    """
    Reconcile a contact's addresses against the list a write supplied.

    Entries carrying an `id` update that address in place, entries without one are
    created, and anything the contact currently has that is absent from the list is
    deleted by the relationship's delete-orphan cascade.

    Updating in place rather than deleting and re-inserting matters: it keeps each
    address's identity and `created_at` stable across an edit, so a client holding
    an id still has a valid one afterwards.
    """
    existing = {address.id: address for address in contact.addresses}
    reconciled: list[Address] = []
    seen: set[int] = set()

    for payload in payloads:
        fields = payload.model_dump(exclude={"id"})

        if payload.id is None:
            reconciled.append(Address(**fields))
            continue

        if payload.id in seen:
            # Two entries claiming the same row: the later one would silently win
            # and the list would hold the same object twice.
            raise DuplicateAddressError(payload.id)
        seen.add(payload.id)

        address = existing.get(payload.id)
        if address is None:
            # Not this contact's address — refuse rather than silently creating a
            # new one, which would hide a client bug behind a duplicate row.
            raise UnknownAddressError(payload.id)

        for field, value in fields.items():
            setattr(address, field, value)
        reconciled.append(address)

    contact.addresses = reconciled


def get_contact(db: Session, contact_id: int) -> Contact | None:
    return db.get(Contact, contact_id)


def get_contact_by_email(db: Session, email: str) -> Contact | None:
    stmt = select(Contact).where(func.lower(Contact.email) == _normalize_email(email))
    return db.execute(stmt).scalar_one_or_none()


def count_contacts(db: Session) -> int:
    return db.execute(select(func.count()).select_from(Contact)).scalar_one()


def list_contacts(
    db: Session,
    *,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
    sort_by: str = "id",
    order: str = "asc",
) -> tuple[list[Contact], int]:
    """Return (page of contacts, total matching count)."""
    stmt = select(Contact)

    if search:
        pattern = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Contact.first_name).like(pattern),
                func.lower(Contact.last_name).like(pattern),
                func.lower(Contact.email).like(pattern),
                func.lower(func.coalesce(Contact.company, "")).like(pattern),
                func.lower(func.coalesce(Contact.phone, "")).like(pattern),
            )
        )

    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()

    if sort_by not in SORTABLE_FIELDS:
        sort_by = "id"
    column = getattr(Contact, sort_by)
    stmt = stmt.order_by(column.desc() if order == "desc" else column.asc())

    items = db.execute(stmt.limit(limit).offset(offset)).scalars().all()
    return list(items), total


def create_contact(db: Session, payload: ContactCreate) -> Contact:
    data = payload.model_dump(exclude={"addresses"})
    data["email"] = _normalize_email(data["email"])
    contact = Contact(**data)

    for address in payload.addresses:
        # There is nothing for an id to refer to yet, so accepting one silently
        # would let a client think it had chosen the address's identity.
        if address.id is not None:
            raise UnexpectedAddressIdError(address.id)

    contact.addresses = [
        Address(**address.model_dump(exclude={"id"})) for address in payload.addresses
    ]
    db.add(contact)
    db.commit()
    db.refresh(contact)
    return contact


def replace_contact(db: Session, contact: Contact, payload: ContactReplace) -> Contact:
    for field, value in payload.model_dump(exclude={"addresses"}).items():
        setattr(contact, field, _normalize_email(value) if field == "email" else value)
    _sync_addresses(contact, payload.addresses)
    db.commit()
    db.refresh(contact)
    return contact


def update_contact(db: Session, contact: Contact, payload: ContactUpdate) -> Contact:
    fields = payload.model_dump(exclude_unset=True, exclude={"addresses"})
    for field, value in fields.items():
        setattr(contact, field, _normalize_email(value) if field == "email" else value)

    if "addresses" in payload.model_fields_set and payload.addresses is not None:
        _sync_addresses(contact, payload.addresses)

    db.commit()
    db.refresh(contact)
    return contact


def delete_contact(db: Session, contact: Contact) -> None:
    db.delete(contact)
    db.commit()
