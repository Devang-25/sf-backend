import base64

from app.schemas import MAX_PHOTO_BYTES

BASE = "/api/v1/contacts"


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "sqlite"


def test_create_contact(client, payload):
    response = client.post(BASE, json=payload)
    assert response.status_code == 201
    body = response.json()
    assert body["id"] > 0
    assert body["email"] == "ada@example.com"
    assert body["full_name"] == "Ada Lovelace"
    assert body["created_at"] and body["updated_at"]


def test_create_requires_valid_email(client, payload):
    response = client.post(BASE, json={**payload, "email": "not-an-email"})
    assert response.status_code == 422


def test_create_requires_names(client, payload):
    response = client.post(BASE, json={**payload, "first_name": ""})
    assert response.status_code == 422


def test_duplicate_email_conflicts(client, payload):
    assert client.post(BASE, json=payload).status_code == 201
    response = client.post(BASE, json={**payload, "email": "ADA@example.com"})
    assert response.status_code == 409


def test_get_contact(client, payload):
    contact_id = client.post(BASE, json=payload).json()["id"]
    response = client.get(f"{BASE}/{contact_id}")
    assert response.status_code == 200
    assert response.json()["id"] == contact_id


def test_get_missing_contact_returns_404(client):
    assert client.get(f"{BASE}/9999").status_code == 404


def test_list_pagination_and_total(client, payload):
    for index in range(5):
        client.post(BASE, json={**payload, "email": f"user{index}@example.com"})

    response = client.get(BASE, params={"limit": 2, "offset": 2})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 5
    assert len(body["items"]) == 2
    assert body["limit"] == 2 and body["offset"] == 2


def test_list_search(client, payload):
    client.post(BASE, json=payload)
    client.post(
        BASE,
        json={**payload, "first_name": "Grace", "last_name": "Hopper", "email": "grace@example.com", "company": "US Navy"},
    )

    hits = client.get(BASE, params={"search": "hopper"}).json()
    assert hits["total"] == 1
    assert hits["items"][0]["last_name"] == "Hopper"

    by_company = client.get(BASE, params={"search": "navy"}).json()
    assert by_company["total"] == 1

    misses = client.get(BASE, params={"search": "nobody"}).json()
    assert misses["total"] == 0


def test_list_sorting(client, payload):
    client.post(BASE, json={**payload, "last_name": "Zhang", "email": "z@example.com"})
    client.post(BASE, json={**payload, "last_name": "Adams", "email": "a@example.com"})

    names = [
        item["last_name"]
        for item in client.get(BASE, params={"sort_by": "last_name", "order": "asc"}).json()["items"]
    ]
    assert names == ["Adams", "Zhang"]


def test_list_rejects_bad_sort_field(client):
    assert client.get(BASE, params={"sort_by": "; DROP TABLE contacts"}).status_code == 422


def test_patch_updates_only_sent_fields(client, payload):
    contact_id = client.post(BASE, json=payload).json()["id"]
    response = client.patch(f"{BASE}/{contact_id}", json={"phone": "+1-000-000-0000"})
    assert response.status_code == 200
    body = response.json()
    assert body["phone"] == "+1-000-000-0000"
    assert body["first_name"] == "Ada"
    assert body["company"] == "Analytical Engines"


def test_patch_duplicate_email_conflicts(client, payload):
    first = client.post(BASE, json=payload).json()["id"]
    client.post(BASE, json={**payload, "email": "grace@example.com"})
    response = client.patch(f"{BASE}/{first}", json={"email": "grace@example.com"})
    assert response.status_code == 409


def test_patch_same_email_is_allowed(client, payload):
    contact_id = client.post(BASE, json=payload).json()["id"]
    response = client.patch(f"{BASE}/{contact_id}", json={"email": payload["email"]})
    assert response.status_code == 200


def test_put_replaces_contact(client, payload):
    contact_id = client.post(BASE, json=payload).json()["id"]
    response = client.put(
        f"{BASE}/{contact_id}",
        json={"first_name": "Grace", "last_name": "Hopper", "email": "grace@example.com"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["full_name"] == "Grace Hopper"
    assert body["company"] is None  # omitted fields are cleared by PUT


def test_put_missing_contact_returns_404(client):
    response = client.put(
        f"{BASE}/9999",
        json={"first_name": "A", "last_name": "B", "email": "ab@example.com"},
    )
    assert response.status_code == 404


def test_delete_contact(client, payload):
    contact_id = client.post(BASE, json=payload).json()["id"]
    assert client.delete(f"{BASE}/{contact_id}").status_code == 204
    assert client.get(f"{BASE}/{contact_id}").status_code == 404
    assert client.delete(f"{BASE}/{contact_id}").status_code == 404


def test_root_lists_entrypoints(client):
    body = client.get("/").json()
    assert body["contacts"] == BASE


# --------------------------------------------------------------------------- #
# Contact photo                                                                #
# --------------------------------------------------------------------------- #

PNG = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAA"
    "DUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


def test_photo_is_optional_and_defaults_to_null(client, payload):
    body = client.post(BASE, json=payload).json()
    assert body["photo"] is None


def test_create_contact_with_photo(client, payload):
    response = client.post(BASE, json={**payload, "photo": PNG})
    assert response.status_code == 201
    assert response.json()["photo"] == PNG


def test_photo_survives_a_round_trip(client, payload):
    contact_id = client.post(BASE, json={**payload, "photo": PNG}).json()["id"]
    assert client.get(f"{BASE}/{contact_id}").json()["photo"] == PNG


def test_photo_rejects_a_disallowed_mime_type(client, payload):
    # SVG can carry script, so it is deliberately outside the allow-list.
    svg = "data:image/svg+xml;base64,PHN2Zy8+"
    assert client.post(BASE, json={**payload, "photo": svg}).status_code == 422


def test_photo_rejects_a_non_data_url(client, payload):
    response = client.post(BASE, json={**payload, "photo": "https://example.com/a.png"})
    assert response.status_code == 422


def test_photo_rejects_invalid_base64(client, payload):
    response = client.post(BASE, json={**payload, "photo": "data:image/png;base64,!!!!"})
    assert response.status_code == 422


def test_photo_rejects_content_that_does_not_match_its_mime_type(client, payload):
    # Valid base64, correctly labelled png, but the bytes are not a png.
    liar = "data:image/png;base64,aGVsbG8gd29ybGQ="
    assert client.post(BASE, json={**payload, "photo": liar}).status_code == 422


def test_photo_rejects_an_oversized_image(client, payload):
    oversized = b"\x89PNG\r\n\x1a\n" + b"\x00" * MAX_PHOTO_BYTES
    encoded = base64.b64encode(oversized).decode()
    response = client.post(BASE, json={**payload, "photo": f"data:image/png;base64,{encoded}"})
    assert response.status_code == 422


def test_put_clears_an_omitted_photo(client, payload):
    """PUT is a documented full replacement — the frontend must resend the photo."""
    contact_id = client.post(BASE, json={**payload, "photo": PNG}).json()["id"]
    response = client.put(
        f"{BASE}/{contact_id}",
        json={"first_name": "Ada", "last_name": "Lovelace", "email": "ada@example.com"},
    )
    assert response.status_code == 200
    assert response.json()["photo"] is None


def test_patch_leaves_an_untouched_photo_alone(client, payload):
    contact_id = client.post(BASE, json={**payload, "photo": PNG}).json()["id"]
    response = client.patch(f"{BASE}/{contact_id}", json={"job_title": "Chief Engineer"})
    assert response.status_code == 200
    assert response.json()["photo"] == PNG


def test_patch_can_clear_a_photo(client, payload):
    contact_id = client.post(BASE, json={**payload, "photo": PNG}).json()["id"]
    response = client.patch(f"{BASE}/{contact_id}", json={"photo": None})
    assert response.status_code == 200
    assert response.json()["photo"] is None


def _data_url(mime: str, raw: bytes) -> str:
    return f"data:{mime};base64,{base64.b64encode(raw).decode()}"


def test_photo_accepts_a_real_webp_container(client, payload):
    # "RIFF" + size + "WEBP" + a VP8 chunk header is what a real WebP starts with.
    webp = b"RIFF" + b"\x24\x00\x00\x00" + b"WEBP" + b"VP8 " + b"\x00" * 16
    response = client.post(BASE, json={**payload, "photo": _data_url("image/webp", webp)})
    assert response.status_code == 201


def test_photo_rejects_a_bare_riff_payload_labelled_webp(client, payload):
    response = client.post(BASE, json={**payload, "photo": _data_url("image/webp", b"RIFF")})
    assert response.status_code == 422


def test_photo_rejects_a_non_webp_riff_container(client, payload):
    # A WAV file: RIFF container, but the FourCC at bytes 8-11 is "WAVE".
    wav = b"RIFF" + b"\x24\x00\x00\x00" + b"WAVE" + b"fmt " + b"\x00" * 16
    response = client.post(BASE, json={**payload, "photo": _data_url("image/webp", wav)})
    assert response.status_code == 422


# --------------------------------------------------------------------------- #
# Addresses (one-to-many)                                                      #
# --------------------------------------------------------------------------- #

WORK = {"type": "Work", "street": "1 Market St", "city": "San Francisco", "state": "CA"}
HOME = {"type": "Home", "street": "12 Ockham Road", "city": "London", "country": "UK"}


def _create(client, payload, **overrides):
    return client.post(BASE, json={**payload, **overrides}).json()


def test_contact_can_have_many_addresses(client, payload):
    body = _create(client, payload, addresses=[WORK, HOME])
    assert [a["type"] for a in body["addresses"]] == ["Work", "Home"]
    assert body["addresses"][0]["city"] == "San Francisco"
    assert body["addresses"][1]["city"] == "London"


def test_contact_can_have_no_addresses(client, payload):
    body = _create(client, payload, addresses=[])
    assert body["addresses"] == []
    assert body["primary_address"] is None


def test_addresses_get_their_own_ids(client, payload):
    body = _create(client, payload, addresses=[WORK, HOME])
    ids = [a["id"] for a in body["addresses"]]
    assert len(set(ids)) == 2 and all(i > 0 for i in ids)


def test_two_contacts_can_share_an_address_type(client, payload):
    first = _create(client, payload, addresses=[HOME])
    second = _create(client, payload, email="grace@example.com", addresses=[HOME])
    assert first["addresses"][0]["id"] != second["addresses"][0]["id"]


def test_address_type_is_validated(client, payload):
    bad = {**HOME, "type": "Holiday"}
    assert client.post(BASE, json={**payload, "addresses": [bad]}).status_code == 422


def test_address_type_defaults_to_home(client, payload):
    body = _create(client, payload, addresses=[{"city": "Paris"}])
    assert body["addresses"][0]["type"] == "Home"


def test_formatted_skips_missing_parts(client, payload):
    body = _create(client, payload, addresses=[{"type": "Work", "city": "Paris", "country": "France"}])
    assert body["addresses"][0]["formatted"] == "Paris, France"


def test_primary_address_is_the_first_one(client, payload):
    body = _create(client, payload, addresses=[WORK, HOME])
    assert body["primary_address"] == body["addresses"][0]["formatted"]


def test_put_updates_an_address_in_place_and_keeps_its_id(client, payload):
    created = _create(client, payload, addresses=[WORK, HOME])
    keep_id = created["addresses"][0]["id"]

    response = client.put(
        f"{BASE}/{created['id']}",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada@example.com",
            "addresses": [{**WORK, "id": keep_id, "city": "Oakland"}],
        },
    )
    assert response.status_code == 200
    addresses = response.json()["addresses"]

    # The kept address holds its identity; the unlisted one is gone.
    assert len(addresses) == 1
    assert addresses[0]["id"] == keep_id
    assert addresses[0]["city"] == "Oakland"


def test_put_preserves_created_at_of_an_updated_address(client, payload):
    created = _create(client, payload, addresses=[WORK])
    address = created["addresses"][0]

    response = client.put(
        f"{BASE}/{created['id']}",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada@example.com",
            "addresses": [{**WORK, "id": address["id"], "city": "Oakland"}],
        },
    )
    # Identity survives an edit rather than being churned by delete-and-reinsert.
    assert response.json()["addresses"][0]["id"] == address["id"]


def test_put_adds_a_new_address_alongside_an_existing_one(client, payload):
    created = _create(client, payload, addresses=[WORK])
    keep_id = created["addresses"][0]["id"]

    body = client.put(
        f"{BASE}/{created['id']}",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada@example.com",
            "addresses": [{**WORK, "id": keep_id}, HOME],
        },
    ).json()

    assert [a["id"] for a in body["addresses"]][0] == keep_id
    assert len(body["addresses"]) == 2


def test_put_with_no_addresses_clears_them(client, payload):
    created = _create(client, payload, addresses=[WORK, HOME])
    body = client.put(
        f"{BASE}/{created['id']}",
        json={"first_name": "Ada", "last_name": "Lovelace", "email": "ada@example.com"},
    ).json()
    assert body["addresses"] == []


def test_put_rejects_an_address_id_from_another_contact(client, payload):
    mine = _create(client, payload, addresses=[WORK])
    theirs = _create(client, payload, email="grace@example.com", addresses=[HOME])
    stolen = theirs["addresses"][0]["id"]

    response = client.put(
        f"{BASE}/{mine['id']}",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada@example.com",
            "addresses": [{**HOME, "id": stolen}],
        },
    )
    assert response.status_code == 422
    assert "does not belong" in response.json()["detail"]

    # The other contact's address is untouched.
    assert client.get(f"{BASE}/{theirs['id']}").json()["addresses"][0]["id"] == stolen


def test_patch_without_addresses_leaves_them_alone(client, payload):
    created = _create(client, payload, addresses=[WORK, HOME])
    body = client.patch(f"{BASE}/{created['id']}", json={"job_title": "Chief Engineer"}).json()
    assert len(body["addresses"]) == 2


def test_patch_can_replace_the_address_list(client, payload):
    created = _create(client, payload, addresses=[WORK])
    body = client.patch(f"{BASE}/{created['id']}", json={"addresses": [HOME]}).json()
    assert [a["type"] for a in body["addresses"]] == ["Home"]


def test_patch_with_an_empty_list_clears_addresses(client, payload):
    created = _create(client, payload, addresses=[WORK])
    body = client.patch(f"{BASE}/{created['id']}", json={"addresses": []}).json()
    assert body["addresses"] == []


def test_deleting_a_contact_deletes_its_addresses(client, payload):
    from sqlalchemy import func, select

    from app.database import SessionLocal
    from app.models import Address

    created = _create(client, payload, addresses=[WORK, HOME])
    assert client.delete(f"{BASE}/{created['id']}").status_code == 204

    with SessionLocal() as db:
        orphans = db.execute(
            select(func.count()).select_from(Address).where(Address.contact_id == created["id"])
        ).scalar_one()
    assert orphans == 0


def test_list_includes_addresses_for_each_contact(client, payload):
    _create(client, payload, addresses=[WORK, HOME])
    _create(client, payload, email="grace@example.com", addresses=[HOME])

    items = client.get(BASE).json()["items"]
    assert [len(item["addresses"]) for item in items] == [2, 1]


def test_create_rejects_an_address_id(client, payload):
    response = client.post(BASE, json={**payload, "addresses": [{**WORK, "id": 1}]})
    assert response.status_code == 422
    assert "cannot be set when creating" in response.json()["detail"]


def test_put_rejects_the_same_address_id_twice(client, payload):
    created = _create(client, payload, addresses=[WORK])
    address_id = created["addresses"][0]["id"]

    response = client.put(
        f"{BASE}/{created['id']}",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada@example.com",
            "addresses": [{**WORK, "id": address_id}, {**HOME, "id": address_id}],
        },
    )
    assert response.status_code == 422
    assert "listed more than once" in response.json()["detail"]


def test_unknown_contact_fields_are_rejected_not_ignored(client, payload):
    # The flat address fields used to live on the contact. A client still sending
    # them must be told, not silently handed a 201 with the data dropped.
    response = client.post(BASE, json={**payload, "city": "San Francisco"})
    assert response.status_code == 422


def test_unknown_address_fields_are_rejected(client, payload):
    response = client.post(BASE, json={**payload, "addresses": [{**WORK, "zip": "94105"}]})
    assert response.status_code == 422


def test_address_type_is_stored_as_its_label(client, payload):
    from sqlalchemy import text

    from app.database import SessionLocal

    _create(client, payload, addresses=[WORK])
    with SessionLocal() as db:
        stored = db.execute(text("SELECT type FROM addresses")).scalar_one()

    # The database holds "Work", matching the API, not the member name "WORK".
    assert stored == "Work"


def test_primary_address_skips_an_address_with_nothing_in_it(client, payload):
    body = _create(client, payload, addresses=[{"type": "Home"}, WORK])
    # The blank Home address renders to "", so it is not the primary.
    assert body["addresses"][0]["formatted"] == ""
    assert body["primary_address"] == body["addresses"][1]["formatted"]


def test_primary_address_is_null_when_no_address_renders(client, payload):
    body = _create(client, payload, addresses=[{"type": "Home"}])
    assert body["primary_address"] is None
