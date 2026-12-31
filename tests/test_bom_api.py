from fastapi.testclient import TestClient

from bgsa.server.app import create_app


def test_project_bom_saves_normalized_entries_and_computed_batch_quantity(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'bom.db'}"
    app = create_app(database_url, trial_mode=False, project_limit=1)

    with TestClient(app) as client:
        session = client.post("/auth/session", json={"nickname": "Milo"}).json()
        headers = {"Authorization": f"Bearer {session['access_token']}"}
        project = client.post(
            "/projects", headers=headers, json={"name": "Clockwork Islands"}
        ).json()
        project_id = project["project_id"]

        updated_bom = client.patch(
            f"/projects/{project_id}/bom",
            headers=headers,
            json={"production_set_count": 100},
        )
        created_entry = client.post(
            f"/projects/{project_id}/components",
            headers=headers,
            json={
                "category": "card",
                "name": "Character deck",
                "quantity_per_set": 1,
                "quantity_unit": "dozen",
                "specifications": {"size": "standard"},
                "unpriced_attributes": {"foil_stamp": "silver"},
            },
        )
        reloaded_bom = client.get(f"/projects/{project_id}/bom", headers=headers)

    assert updated_bom.status_code == 200
    assert created_entry.status_code == 201
    entry = created_entry.json()
    assert entry["entry_id"]
    assert entry["quantity_per_set"] == 12
    assert entry["quantity_unit"] == "piece"
    assert entry["total_quantity"] == 1200
    assert entry["unpriced_attributes"] == {"foil_stamp": "silver"}
    assert reloaded_bom.json() == {
        "production_set_count": 100,
        "items": [entry],
    }


def test_six_category_schemas_allow_multiple_independent_entries_and_explicit_removal(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'categories.db'}", trial_mode=False, project_limit=1)
    specifications = {
        "card": {"size": "standard", "material": "linen", "finish": "matte"},
        "die": {"face_count": 6, "size": "16 mm", "material": "wood"},
        "wooden_piece": {"shape": "cube", "size": "12 mm", "color": "blue"},
        "game_board": {"size": "large", "thickness": "2 mm", "fold_type": "four-panel"},
        "box": {"size": "large", "box_type": "magnetic", "material": "cardboard"},
        "rulebook": {"size": "A5", "page_count": 24, "binding": "saddle stitch"},
    }

    with TestClient(app) as client:
        session = client.post("/auth/session", json={"nickname": "Milo"}).json()
        headers = {"Authorization": f"Bearer {session['access_token']}"}
        project = client.post("/projects", headers=headers, json={"name": "Schemas"}).json()
        project_id = project["project_id"]
        created = []
        for category, fields in specifications.items():
            for name in (category, f"{category} extra"):
                created.append(client.post(
                    f"/projects/{project_id}/components",
                    headers=headers,
                    json={"category": category, "name": name, "quantity_per_set": 2,
                          "specifications": fields},
                ))
        first_card = client.post(
            f"/projects/{project_id}/components", headers=headers,
            json={"category": "card", "name": "Character cards", "quantity_per_set": 3,
                  "specifications": {"size": "standard"}},
        ).json()
        second_card = client.post(
            f"/projects/{project_id}/components", headers=headers,
            json={"category": "card", "name": "Event cards", "quantity_per_set": 5},
        ).json()
        edited = client.patch(
            f"/projects/{project_id}/components/{first_card['entry_id']}",
            headers=headers, json={"specifications": {"material": "plastic"}},
        )
        removed = client.delete(
            f"/projects/{project_id}/components/{second_card['entry_id']}", headers=headers
        )
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()

    assert [response.status_code for response in created] == [201] * 12
    created_ids = [response.json()["entry_id"] for response in created]
    assert all(created_ids)
    assert len(set(created_ids)) == 12
    assert edited.json()["entry_id"] == first_card["entry_id"]
    assert edited.json()["specifications"] == {"size": "standard", "material": "plastic"}
    assert removed.status_code == 204
    card_items = [item for item in bom["items"] if item["category"] == "card"]
    created_card_ids = {
        response.json()["entry_id"] for response in created
        if response.json()["category"] == "card"
    }
    assert {item["entry_id"] for item in card_items} == created_card_ids | {
        first_card["entry_id"]
    }
    assert second_card["entry_id"] not in {item["entry_id"] for item in card_items}


def test_invalid_counts_and_unknown_fixed_specification_fields_are_rejected(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'invalid.db'}", trial_mode=False, project_limit=1)

    with TestClient(app) as client:
        session = client.post("/auth/session", json={"nickname": "Milo"}).json()
        headers = {"Authorization": f"Bearer {session['access_token']}"}
        project = client.post("/projects", headers=headers, json={"name": "Validation"}).json()
        project_id = project["project_id"]
        created = client.post(
            f"/projects/{project_id}/components", headers=headers,
            json={"category": "card", "name": "Deck", "quantity_per_set": 4},
        ).json()
        invalid_production = client.patch(
            f"/projects/{project_id}/bom", headers=headers,
            json={"production_set_count": 0},
        )
        invalid_quantity = client.post(
            f"/projects/{project_id}/components", headers=headers,
            json={"category": "die", "name": "D6", "quantity_per_set": 1.5},
        )
        invalid_specification = client.post(
            f"/projects/{project_id}/components", headers=headers,
            json={"category": "card", "name": "Deck", "quantity_per_set": 1,
                  "specifications": {"dimension": "standard"}},
        )
        invalid_project_bom = client.patch(
            f"/projects/{project_id}", headers=headers,
            json={"content": {"bom": {"production_set_count": 9, "items": []}}},
        )
        project_content_update = client.patch(
            f"/projects/{project_id}", headers=headers,
            json={"content": {"brief": "Keep the saved BOM"}},
        )
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()

    assert invalid_production.status_code == 422
    assert invalid_quantity.status_code == 422
    assert invalid_specification.status_code == 422
    assert invalid_project_bom.status_code == 422
    assert project_content_update.status_code == 200
    assert bom["items"][0]["entry_id"] == created["entry_id"]
