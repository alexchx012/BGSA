from uuid import uuid4

from fastapi.testclient import TestClient

from bgsa.server.app import create_app


def test_quote_preview_reports_blockers_without_saving_or_advancing_project(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'blocked-quote.db'}", trial_mode=True)

    with TestClient(app) as client:
        headers, project = _create_project(client)
        version = _add_component(
            client,
            project["project_id"],
            headers,
            project["version"],
            "card",
            "Incomplete deck",
            {},
        )
        preview = client.post(
            f"/projects/{project['project_id']}/quotes/preview",
            headers=headers,
            json={"expected_version": version},
        )
        quotes = client.get(f"/projects/{project['project_id']}/quotes", headers=headers).json()
        latest_project = client.get(
            f"/projects/{project['project_id']}", headers=headers
        ).json()

    assert preview.status_code == 422
    assert preview.json()["detail"]["code"] == "quote_blocked"
    assert [item["field"] for item in preview.json()["detail"]["blocking_fields"]] == [
        "size",
        "material",
    ]
    assert quotes["history"] == []
    assert quotes["current_quote"] is None
    assert quotes["current_rule_version"] == "simulated-v1"
    assert quotes["needs_recalculation"] is True
    assert latest_project["version"] == version


def test_quote_preview_confirmation_and_recalculation_keep_history(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'quote-history.db'}", trial_mode=True)

    with TestClient(app) as client:
        headers, project = _create_project(client)
        version = _add_component(
            client,
            project["project_id"],
            headers,
            project["version"],
            "card",
            "Character deck",
            {"size": "standard", "material": "linen"},
        )
        first_preview_version = version

        first_preview = client.post(
            f"/projects/{project['project_id']}/quotes/preview",
            headers=headers,
            json={"expected_version": version},
        )
        quote_state_before_save = client.get(
            f"/projects/{project['project_id']}/quotes", headers=headers
        ).json()
        first_quote, version = _confirm_quote(
            client, project["project_id"], headers, version, "quote-1", "step-1"
        )
        duplicate_quote = client.post(
            f"/projects/{project['project_id']}/quotes",
            headers={**headers, **_write_headers("quote-1", "step-1")},
            json={"expected_version": version - 1},
        )

        version = _update_production_count(
            client, project["project_id"], headers, version, 2000
        )
        stale_history = client.get(
            f"/projects/{project['project_id']}/quotes", headers=headers
        ).json()
        second_preview = client.post(
            f"/projects/{project['project_id']}/quotes/preview",
            headers=headers,
            json={"expected_version": version},
        )
        second_quote, _ = _confirm_quote(
            client, project["project_id"], headers, version, "quote-2", "step-2"
        )
        final_quotes = client.get(
            f"/projects/{project['project_id']}/quotes", headers=headers
        ).json()

    assert first_preview.status_code == 200
    preview = first_preview.json()
    assert preview["is_preview"] is True
    assert preview["project_version"] == first_preview_version
    assert preview["total_fen"] > 0
    assert preview["line_items"][0]["assumptions"][0]["field"] == "finish"
    assert quote_state_before_save["history"] == []

    assert first_quote.status_code == 201
    assert first_quote.json()["rule_version"] == "simulated-v1"
    assert first_quote.json()["currency"] == "CNY"
    assert first_quote.json()["input_snapshot"]["production_set_count"] == 1
    assert duplicate_quote.status_code == 201
    assert duplicate_quote.json()["quote_id"] == first_quote.json()["quote_id"]

    assert stale_history["current_quote"] is None
    assert stale_history["history"][0]["is_current"] is False
    assert stale_history["needs_recalculation"] is True
    assert second_preview.status_code == 200
    assert second_quote.status_code == 201
    assert second_quote.json()["input_snapshot"]["production_set_count"] == 2000
    assert second_quote.json()["total_fen"] > first_quote.json()["total_fen"]
    assert second_quote.json()["per_set_fen"] < first_quote.json()["per_set_fen"]
    assert len(final_quotes["history"]) == 2
    assert final_quotes["current_quote"]["quote_id"] == second_quote.json()["quote_id"]
    assert final_quotes["history"][0]["is_current"] is True


def test_quote_creation_rejects_reused_idempotency_key_with_different_payload(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'quote-idempotency.db'}", trial_mode=True)

    with TestClient(app) as client:
        headers, project = _create_project(client)
        version = _add_component(
            client,
            project["project_id"],
            headers,
            project["version"],
            "card",
            "Character deck",
            {"size": "standard", "material": "paper"},
        )
        first_quote, version = _confirm_quote(
            client, project["project_id"], headers, version, "reuse-op", "reuse-step"
        )
        conflict = client.post(
            f"/projects/{project['project_id']}/quotes",
            headers={**headers, **_write_headers("reuse-op", "reuse-step")},
            json={"expected_version": version},
        )
        quotes = client.get(f"/projects/{project['project_id']}/quotes", headers=headers).json()

    assert first_quote.status_code == 201
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "idempotency_conflict"
    assert len(quotes["history"]) == 1


def test_other_component_requires_price_or_explicit_customer_exclusion(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'other-component.db'}", trial_mode=True)

    with TestClient(app) as client:
        headers, project = _create_project(client)
        project_id = project["project_id"]
        other = client.post(
            f"/projects/{project_id}/components",
            headers={**headers, **_write_headers()},
            json={
                "expected_version": 1,
                "category": "other",
                "name": "Custom insert tray",
                "quantity_per_set": 2,
                "quantity_unit": "box",
                "specifications": {
                    "size": "28 × 20 cm",
                    "description": "Molded plastic tray",
                },
            },
        )
        entry = other.json()
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()
        blocked = client.post(
            f"/projects/{project_id}/quotes/preview",
            headers=headers,
            json={"expected_version": bom["project_version"]},
        )
        priced = client.patch(
            f"/projects/{project_id}/components/{entry['entry_id']}",
            headers={**headers, **_write_headers()},
            json={
                "expected_version": bom["project_version"],
                "customer_unit_price": {
                    "amount": "0.08",
                    "currency": "CNY",
                    "unit": "box",
                },
            },
        )
        priced_version = client.get(f"/projects/{project_id}/bom", headers=headers).json()[
            "project_version"
        ]
        full_preview = client.post(
            f"/projects/{project_id}/quotes/preview",
            headers=headers,
            json={"expected_version": priced_version},
        )
        standard = client.post(
            f"/projects/{project_id}/components",
            headers={**headers, **_write_headers()},
            json={
                "expected_version": priced_version,
                "category": "card",
                "name": "Character cards",
                "quantity_per_set": 1,
                "specifications": {"size": "standard", "material": "paper"},
            },
        )
        current_version = client.get(f"/projects/{project_id}/bom", headers=headers).json()[
            "project_version"
        ]
        excluded = client.patch(
            f"/projects/{project_id}/components/{entry['entry_id']}",
            headers={**headers, **_write_headers()},
            json={"expected_version": current_version, "excluded_from_quote": True},
        )
        excluded_version = client.get(f"/projects/{project_id}/bom", headers=headers).json()[
            "project_version"
        ]
        partial_preview = client.post(
            f"/projects/{project_id}/quotes/preview",
            headers=headers,
            json={"expected_version": excluded_version},
        )
        saved, _ = _confirm_quote(
            client,
            project_id,
            headers,
            excluded_version,
            "partial-quote",
            "confirm-partial",
        )
        quote_state = client.get(f"/projects/{project_id}/quotes", headers=headers).json()
        saved_bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()

    assert other.status_code == 201
    assert entry["quantity_unit"] == "box"
    assert entry["specifications"] == {
        "size": "28 × 20 cm",
        "description": "Molded plastic tray",
    }
    assert blocked.status_code == 422
    assert blocked.json()["detail"]["blocking_fields"][0]["field"] == "customer_unit_price"
    assert priced.status_code == 200
    assert priced.json()["customer_unit_price"] == {
        "amount": "0.08",
        "currency": "CNY",
        "unit": "box",
        "source": "customer",
    }
    assert full_preview.status_code == 200
    assert full_preview.json()["is_partial"] is False
    assert full_preview.json()["line_items"][0]["line_total_fen"] == 16
    assert partial_preview.status_code == 200
    assert partial_preview.json()["is_partial"] is True
    assert partial_preview.json()["excluded_items"][0]["name"] == "Custom insert tray"
    assert saved.status_code == 201
    assert saved.json()["is_partial"] is True
    assert quote_state["current_quote"]["is_partial"] is True
    assert quote_state["history"][0]["excluded_items"][0]["entry_id"] == entry["entry_id"]
    assert saved_bom["items"][0]["excluded_from_quote"] is True


def test_customer_price_per_dozen_is_calculated_against_normalized_piece_quantity(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'other-dozen-price.db'}", trial_mode=True)

    with TestClient(app) as client:
        headers, project = _create_project(client)
        response = client.post(
            f"/projects/{project['project_id']}/components",
            headers={**headers, **_write_headers()},
            json={
                "expected_version": 1,
                "category": "other",
                "name": "Wooden tokens",
                "quantity_per_set": 1,
                "quantity_unit": "dozen",
                "customer_unit_price": {
                    "amount": "0.96",
                    "currency": "CNY",
                    "unit": "dozen",
                },
            },
        )
        entry = response.json()
        preview = client.post(
            f"/projects/{project['project_id']}/quotes/preview",
            headers=headers,
            json={"expected_version": 2},
        )

    assert response.status_code == 201
    assert entry["quantity_per_set"] == 12
    assert entry["quantity_unit"] == "piece"
    assert entry["customer_unit_price"]["unit"] == "dozen"
    assert preview.status_code == 200
    assert preview.json()["line_items"][0]["line_total_fen"] == 96
    assert preview.json()["line_items"][0]["customer_unit_price"] == {
        "amount": "0.96",
        "currency": "CNY",
        "unit": "dozen",
        "source": "customer",
    }


def test_unpriced_custom_attributes_are_retained_without_changing_a_quote(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'unpriced-custom-attributes.db'}", trial_mode=True)

    with TestClient(app) as client:
        with_attribute_headers, with_attribute_project = _create_project(client)
        without_attribute_headers, without_attribute_project = _create_project(client)
        component_payload = {
            "category": "card",
            "name": "Main deck",
            "quantity_per_set": 54,
            "specifications": {"size": "standard", "material": "paper"},
        }
        with_attribute = client.post(
            f"/projects/{with_attribute_project['project_id']}/components",
            headers={**with_attribute_headers, **_write_headers()},
            json={
                "expected_version": with_attribute_project["version"],
                **component_payload,
                "unpriced_attributes": {"foil_stamp": "silver"},
            },
        )
        without_attribute = client.post(
            f"/projects/{without_attribute_project['project_id']}/components",
            headers={**without_attribute_headers, **_write_headers()},
            json={
                "expected_version": without_attribute_project["version"],
                **component_payload,
            },
        )
        with_attribute_bom = client.get(
            f"/projects/{with_attribute_project['project_id']}/bom",
            headers=with_attribute_headers,
        ).json()
        without_attribute_bom = client.get(
            f"/projects/{without_attribute_project['project_id']}/bom",
            headers=without_attribute_headers,
        ).json()
        priced_preview = client.post(
            f"/projects/{with_attribute_project['project_id']}/quotes/preview",
            headers=with_attribute_headers,
            json={"expected_version": with_attribute_bom["project_version"]},
        )
        baseline_preview = client.post(
            f"/projects/{without_attribute_project['project_id']}/quotes/preview",
            headers=without_attribute_headers,
            json={"expected_version": without_attribute_bom["project_version"]},
        )
        saved_bom = client.get(
            f"/projects/{with_attribute_project['project_id']}/bom",
            headers=with_attribute_headers,
        ).json()

    assert with_attribute.status_code == 201
    assert without_attribute.status_code == 201
    assert priced_preview.status_code == 200
    assert baseline_preview.status_code == 200
    assert saved_bom["items"][0]["unpriced_attributes"] == {"foil_stamp": "silver"}
    assert priced_preview.json()["line_items"][0]["line_total_fen"] == baseline_preview.json()[
        "line_items"
    ][0]["line_total_fen"]
    assert "foil_stamp" not in priced_preview.json()["line_items"][0]["specifications_used"]


def _create_project(client: TestClient) -> tuple[dict, dict]:
    session = client.post("/auth/session", json={"nickname": "Milo"}).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    project = client.post(
        "/projects",
        headers={**headers, **_write_headers()},
        json={"name": "Quote project"},
    ).json()
    return headers, project


def _add_component(
    client: TestClient,
    project_id: str,
    headers: dict,
    expected_version: int,
    category: str,
    name: str,
    specifications: dict,
) -> int:
    response = client.post(
        f"/projects/{project_id}/components",
        headers={**headers, **_write_headers()},
        json={
            "expected_version": expected_version,
            "category": category,
            "name": name,
            "quantity_per_set": 1,
            "specifications": specifications,
        },
    )
    assert response.status_code == 201
    return client.get(f"/projects/{project_id}/bom", headers=headers).json()["project_version"]


def _update_production_count(
    client: TestClient,
    project_id: str,
    headers: dict,
    expected_version: int,
    production_set_count: int,
) -> int:
    response = client.patch(
        f"/projects/{project_id}/bom",
        headers={**headers, **_write_headers()},
        json={
            "expected_version": expected_version,
            "production_set_count": production_set_count,
        },
    )
    assert response.status_code == 200
    return response.json()["project_version"]


def _confirm_quote(
    client: TestClient,
    project_id: str,
    headers: dict,
    expected_version: int,
    operation_id: str | None = None,
    step_id: str | None = None,
) -> tuple:
    operation_id = operation_id or str(uuid4())
    step_id = step_id or str(uuid4())
    response = client.post(
        f"/projects/{project_id}/quotes",
        headers={**headers, **_write_headers(operation_id, step_id)},
        json={"expected_version": expected_version},
    )
    return response, response.json().get("project_version")


def _write_headers(operation_id: str | None = None, step_id: str | None = None) -> dict:
    return {
        "X-Operation-Id": operation_id or str(uuid4()),
        "Idempotency-Key": step_id or str(uuid4()),
    }
