"""Crow deal terms generated from the CR3A adapter (phase 4). The adjudicator-code run is in test_robot_fake.py."""
import json
import re

import pytest

from conftest import KIT
from roaas.robots import get_adapter
from roaas.settlement import crow_terms as ct

CR3A = get_adapter("dobot_cr3a")
FP = "0e811c503e02aa59faa288365e0f80023603ee9cfcd64f3ac4e67200960289af"


def placeholders(node):
    text = json.dumps(node)
    return set(re.findall(r"\{\{([A-Za-z][A-Za-z0-9]*)(?:\.length)?\}\}", text))


def test_template_shape_and_limits():
    t = ct.template(CR3A, FP)
    assert t["deliverable"]["format"] == "application/json"
    assert 1 <= len(t["checks"]) <= 20 and all(c["required"] for c in t["checks"])
    assert len({c["id"] for c in t["checks"]}) == len(t["checks"])
    assert ct.floats_in(t) == []                                     # Crow ADR-0022: integers only
    assert placeholders(t) <= set(ct.scope_rules(CR3A))                    # only fields the scope gives
    sig = next(c for c in t["checks"] if c["type"] == "signature_valid")
    assert sig["publicKey"]["spkiSha256"] == f"sha256:{FP}" and sig["message"]["jsonEquals"] == "/manifest"
    kinds = {c["type"] for c in t["checks"]}
    assert {"json_schema", "signature_valid", "equal_lengths", "monotonic_column", "hidden_characters_max"} <= kinds


def test_rehearsal_terms_only_accept_the_simulator():
    def simulator_const(t):
        run = next(c for c in t["checks"] if c["id"] == "run")
        return run["schema"]["properties"]["manifest"]["properties"]["recorder"]["properties"]["simulator"]["const"]
    assert simulator_const(ct.template(CR3A, FP)) is False
    r = ct.template(CR3A, FP, rehearsal=True)
    assert simulator_const(r) is True and r["deliverable"]["description"].startswith("REHEARSAL ONLY")


def test_bad_fingerprint_refused():
    with pytest.raises(ValueError):
        ct.template(CR3A, "ABC")


def test_adapter_config_guards_the_delivery_window():
    cfg = ct.adapter_config(CR3A, "https://roaas.example.app")
    assert cfg["sellerApi"]["quote"] == "https://roaas.example.app/api/crow/quote"
    assert cfg["timing"]["deliverWithinSec"] > 7200 and cfg["scope"] == ct.scope_rules(CR3A)
    with pytest.raises(ValueError):
        ct.adapter_config(CR3A, "https://x.app", timing={"deliverWithinSec": 7200})
    # D27: quotes only for buyers with a credential, read by Crow's adapter from its own variable
    assert cfg["quoteAuth"] == {"kind": "bearer", "env": "ROAAS_QUOTE_CREDENTIALS"}
    assert cfg["quoteAuth"]["env"] != cfg["sellerApi"]["auth"]["env"]          # Crow refuses one variable named twice
    assert "quoteAuth" not in ct.adapter_config(CR3A, "https://x.app", quote_auth=False)


def test_buyers_may_propose_a_price_and_a_window():
    opts = ct.adapter_config(CR3A, "https://x.app")["options"]
    assert opts["offerPrice"] == {"type": "string", "pattern": "^[1-9][0-9]{0,30}$"}
    assert opts["deliverWithinSec"] == {"type": "integer", "min": 7201, "max": 1209600}


def test_scope_for_orders():
    raw = (KIT / "example_order.json").read_bytes()
    scope = ct.scope_for_order(raw)
    assert scope["task"] == "joint_waypoints" and scope["orderText"] == raw.decode()
    assert scope["nonce"] == "3f9a6c1e8b2d47f0a5c9e1b7d3f20864" and len(scope["orderSha256"]) == 64
    with pytest.raises(ValueError):                                  # a 12-hex test nonce cannot go to Crow
        ct.scope_for_order((KIT / "order_microtest.json").read_bytes())


def test_fill_matches_the_adapter_semantics():
    scope = {"a": "x", "n": 3, "l": ["p", "q"]}
    assert ct.fill("{{n}}", scope) == 3                              # a whole placeholder keeps the value's type
    assert ct.fill("n={{n}}, l={{l}}, {{l.length}}", scope) == "n=3, l=p, q, 2"
    assert ct.fill("\\{{a}}", scope) == "{{a}}"                      # escaped
    assert ct.fill({"k": ["{{a}}"]}, scope) == {"k": ["x"]}


def test_terms_for_an_order():
    raw = (KIT / "example_order.json").read_bytes()
    terms = ct.terms_for(ct.template(CR3A, FP), ct.scope_for_order(raw))
    assert placeholders(terms) == set()
    assert terms["acceptance"]["rubric"] == {"passThreshold": 0, "criteria": []}
    order_check = next(c for c in terms["acceptance"]["deterministicChecks"] if c["id"] == "order-text")
    assert order_check["schema"]["properties"]["order_text"]["const"] == raw.decode()


def test_offer_catalogue_is_generated_from_the_adapter():
    cat = ct.offers_catalog(CR3A, {"token": "T"}, "https://roaas.example.app")
    assert [o["task"] for o in cat["offers"]] == ["joint_waypoints", "repeatability"]
    jw = cat["offers"][0]
    env = CR3A.public_limits()["allowed_envelope_deg"]
    assert jw["order"]["params_schema"]["properties"]["waypoints"]["items"]["prefixItems"][0] == \
        {"type": "number", "minimum": env[0][0], "maximum": env[0][1]}
    assert cat["offers"][1]["order"]["params_schema"]["properties"]["repetitions"]["maximum"] == 10
    assert "card" not in jw["how_to_order"]


def test_offer_catalogue_offers_no_speed_above_the_unattended_limit():
    from roaas.core.approval import EmailApproved
    assert CR3A.public_limits()["max_speed_factor"] > EmailApproved.MAX_SPEED == 75      # the lab's own limit stays
    for o in ct.offers_catalog(CR3A, {"token": "T"}, "https://roaas.example.app")["offers"]:
        assert o["order"]["params_schema"]["properties"]["speed_factor"]["maximum"] == 75
        assert o["limits"]["max_speed_factor"] == 75


def test_offer_catalogue_sends_buyers_to_the_card_with_their_price_in_terms():
    card = "https://seller.example.app/agent.json"
    cat = ct.offers_catalog(CR3A, {"token": "T"}, "https://roaas.example.app", card_url=card)
    for o in cat["offers"]:
        how = o["how_to_order"]
        assert how["card"] == card
        assert "terms.price" in how["how"] and "Do not put options.offerPrice" in how["how"]
        assert o["propose"]["how"].startswith("Only for a direct quote")


def test_committed_catalogue_names_the_production_card():
    import json
    from pathlib import Path
    cat = json.loads((Path(__file__).resolve().parents[2] / "crow" / "offers.json").read_text())
    assert {o["how_to_order"]["card"] for o in cat["offers"]} == {"https://roaas-seller.roaas-cloud.workers.dev/agent.json"}
