"""Witness163 coherence trusts."""
import copy
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import publish_journal as journal  # noqa: E402

KEY = b"k" * 40
VOID = ("not_earned_junk_knob_or_blocked_"
        "named_not_authenticity")
TRUSTS = (
    'receipt_chain_disjoint_dioritewardship_replay_window_nested_alarm_pegmatitewardship_token_repeat_conjunction_coherence_trust',
    'segment_nested_disjoint_hecatonheptacontastylar_replay_window_union_entry_none_conjunction_coherence_trust',
    'witness_domain_hecatonheptacontastylar_hecatonoctacontastylar_repeat_tail_isegoria_replay_nested_disjoint_conjunction_coherence_trust',
    'receipt_domain_hecatonheptacontastylar_hecatonoctacontastylar_repeat_counter_current_window_conjunction_coherence_trust',
    'placement_hecatonheptacontastylar_hecatonoctacontastylar_attest_isegoria_token_repeat_auth_stamp_conjunction_coherence_trust',
    'repair_ephoreia_replay_nested_disjoint_chain_hecatonheptacontastylar_token_repeat_count_conjunction_coherence_trust',
    'generation_auth_hecatonheptacontastylar_hecatonoctacontastylar_token_repeat_skytale_replay_nested_disjoint_conjunction_coherence_trust',
    'legacy_alarm_segment_nested_disjoint_prytaneia_replay_window_loc_token_dup_conjunction_coherence_trust')
FIELDS = (
    "append_receipt", "append_receipt_at_seq",
    "append_receipt_writes",
    "append_receipt_writes_anchored",
    "append_receipt_anchored_lag",
    "append_receipt_chain", "append_receipt_head_hash",
    "seen_txids", "seen_name_hashes", "pruned_segments",
    "head", "append_witness",
    "append_witness_checkpoint_entries",
    "append_witness_log_entries",
    "append_witness_checkpoint_exact",
    "append_witness_checkpoint_tail",
    "status_generation", "status_generation_auth",
    "status_generation_window", "state_auth",
    "repair_head", "anchor_mode", "restore_scope",
    "restore_scope_bound", "restore_ancestor_placement",
    "ancestor_placement_attestation", "alarms",
    "repair_count", "repair_epoch", "repair_chain",
    "repair_epoch_anchor", "repair_chain_digest",
    "repair_keys_hash", "bloom_repair_receipts",
    "repair_capacity_remaining", "legacy_loc",
    "legacy_prefix_bound_entries", "pre7_rotation_due",
    "append_witness_migration_at_seq",
    "witness_migration_at_seq", "append_witness_domain",
    "pre7_pruned_tombstone_keys", "blocked", "seq",
    "append_witness_domain",
    "append_witness_domain_at_seq",
    "append_receipt_domain",
    "append_receipt_migration_window",
    "ancestor_placement_at_seq",
    "ancestor_placement_weakened_at_seq",
    "pruned_bloom_fp_estimate",
    "coordinated_snapshot_replay",
    "identical_copy_window", "post_final_window",
    "receipt_rollback_window", "repair_head",
    "snapshot_replay_window", "rollback_replay_window",
    "migration_replay_window",
    "checkpoint_replay_window", "anchor_replay_window",
    "tail_replay_window", "head_replay_window",
    "segment_replay_window", "repair_replay_window",
    "generation_replay_window", "legacy_replay_window",
    "bloom_replay_window", "custody_replay_window",
    "embargo_replay_window", "quarantine_replay_window",
    "sequester_replay_window", "vault_replay_window",
    "ledger_replay_window", "journal_replay_window",
    "publish_replay_window", "witness_replay_window",
    "receipt_replay_window", "placement_replay_window",
    "attestation_replay_window", "forfeiture_replay_window",
    "garnishment_replay_window", "depot_replay_window",
    "storehouse_replay_window", "treasury_replay_window",
    "depository_replay_window", "audit_replay_window",
    "forensic_replay_window", "evidence_replay_window",
    "provenance_replay_window", "attachment_replay_window",
    "injunction_replay_window", "strongbox_replay_window",
    "lockbox_replay_window", "safekeeping_replay_window",
    "custodian_replay_window", "docket_replay_window",
    "register_replay_window", "chronicle_replay_window",
    "annals_replay_window", "sequestration_replay_window",
    "conservatorship_replay_window", "coffer_replay_window",
    "stronghold_replay_window", "bullion_replay_window",
    "specie_replay_window", "ledgerbook_replay_window",
    "daybook_replay_window", "cartulary_replay_window",
    "formulary_replay_window", "custodianship_replay_window",
    "trusteeship_replay_window", "folio_replay_window",
    "codex_replay_window", "scroll_replay_window",
    "tablet_replay_window", "vellum_replay_window",
    "papyrus_replay_window", "stele_replay_window",
    "obelisk_replay_window", "wardship_replay_window", "tutelage_replay_window",
    "bifolium_replay_window", "rubric_replay_window",
    "colophon_replay_window", "marginalia_replay_window",
    "incunabulum_replay_window", "breviary_replay_window",
    "psalter_replay_window", "antiphonary_replay_window",
    "regentship_replay_window",
    "viceroyship_replay_window", "catchword_replay_window",
    "incipit_replay_window", "foliation_replay_window",
    "glossarium_replay_window", "gradual_replay_window",
    "hymnary_replay_window", "sacramentary_replay_window",
    "pontifical_replay_window",
    "bailiffship_replay_window",
    "sheriffship_replay_window", "flyleaf_replay_window",
    "headpiece_replay_window", "pagination_replay_window",
    "scholium_replay_window", "missal_replay_window",
    "responsorial_replay_window", "troparion_replay_window",
    "euchologion_replay_window",
    "reeveship_replay_window",
    "marshalship_replay_window", "endpaper_replay_window",
    "frontispiece_replay_window", "gathering_replay_window",
    "erratum_replay_window", "martyrology_replay_window",
    "vesperal_replay_window", "kontakion_replay_window",
    "horologion_replay_window",
    "seneschalship_replay_window",
    "beadleship_replay_window", "prologue_replay_window",
    "epilogue_replay_window", "appendix_replay_window",
    "addendum_replay_window", "hagiography_replay_window",
    "antiphonal_replay_window", "typikon_replay_window",
    "portiforium_replay_window",
    "chamberlainship_replay_window",
    "vergership_replay_window", "foreword_replay_window",
    "afterword_replay_window", "supplement_replay_window",
    "corrigendum_replay_window", "hymnography_replay_window",
    "cantatorium_replay_window", "ordinale_replay_window",
    "diurnale_replay_window",
    "portership_replay_window",
    "sextonship_replay_window", "preface_replay_window",
    "postscript_replay_window", "annexure_replay_window",
    "errata_replay_window", "psalmody_replay_window",
    "graduale_replay_window", "rituale_replay_window",
    "nocturnale_replay_window",
    "gatekeepership_replay_window",
    "doorwardship_replay_window", "introduction_replay_window",
    "conclusion_replay_window", "supplementum_replay_window",
    "addenda_replay_window", "hymnody_replay_window",
    "processional_replay_window", "benedictional_replay_window",
    "collectary_replay_window",
    "towerwardship_replay_window",
    "hallwardship_replay_window", "prooemium_replay_window",
    "peroration_replay_window", "additamentum_replay_window",
    "corrigenda_replay_window", "hymnarium_replay_window",
    "antiphonale_replay_window", "agiasmatarion_replay_window",
    "collectarium_replay_window",
    "keepwardship_replay_window",
    "courtwardship_replay_window", "praefatio_replay_window",
    "afterwordium_replay_window", "appendicium_replay_window",
    "emendanda_replay_window", "psalterium_replay_window",
    "responsoriale_replay_window", "benedictionarium_replay_window",
    "sacramentarium_replay_window",
    "bastionwardship_replay_window",
    "baileywardship_replay_window", "prolegomenon_replay_window",
    "epilogium_replay_window", "annexium_replay_window",
    "castiganda_replay_window", "cantualium_replay_window",
    "versicularium_replay_window", "euchologium_replay_window",
    "mysterium_replay_window",
    "citadelwardship_replay_window",
    "rampartwardship_replay_window", "porticulum_replay_window",
    "vestibulum_replay_window", "annexa_replay_window",
    "castigatorium_replay_window", "cantorium_replay_window",
    "versorium_replay_window", "eucharium_replay_window",
    "mystarium_replay_window",
    "fortresswardship_replay_window",
    "bulwarkwardship_replay_window", "propylaeum_replay_window",
    "atrium_replay_window", "appendicula_replay_window",
    "correctorium_replay_window", "chantorium_replay_window",
    "antiphonarium_replay_window", "liturgium_replay_window",
    "arcaniarium_replay_window",
    "barbicanwardship_replay_window",
    "redoubtwardship_replay_window", "peristyle_replay_window",
    "impluvium_replay_window", "lobulus_replay_window",
    "emendatorium_replay_window", "canticlearium_replay_window",
    "responsorium_replay_window", "sacrarium_replay_window",
    "secretarium_replay_window",
    "ravelinwardship_replay_window",
    "lunettewardship_replay_window", "colonnade_replay_window",
    "compluvium_replay_window", "auricula_replay_window",
    "correctarium_replay_window", "psalmodium_replay_window",
    "gradualium_replay_window", "reliquarium_replay_window",
    "sigillarium_replay_window",
    "tenaillewardship_replay_window",
    "caponierwardship_replay_window", "loggia_replay_window",
    "exedra_replay_window", "concha_replay_window",
    "repertorium_replay_window", "troparium_replay_window",
    "sequentiarium_replay_window", "chrismarium_replay_window",
    "pyxarium_replay_window",
    "counterscarpwardship_replay_window",
    "glaciswardship_replay_window", "hypostyle_replay_window",
    "pronaos_replay_window", "bema_replay_window",
    "opisthodomos_replay_window", "scriptorium_replay_window",
    "armarium_replay_window", "eucharistarium_replay_window",
    "ciborium_replay_window",
    "dioritewardship_replay_window",
    "pegmatitewardship_replay_window", "hecatonheptacontastylar_replay_window",
    "hecatonoctacontastylar_replay_window", "isegoria_replay_window",
    "proxenia_replay_window", "ephoreia_replay_window",
    "prytaneia_replay_window", "skytale_replay_window",
    "ostrakismos_replay_window",
    "trachytewardship_replay_window",
    "phonolitewardship_replay_window", "hecatonpentacontastylar_replay_window",
    "hecatonhexacontastylar_replay_window", "politeia_replay_window",
    "klerouchia_replay_window", "dikasterion_replay_window",
    "epimeleteia_replay_window", "tamieion_replay_window",
    "peribolos_replay_window",
    "rhyolitewardship_replay_window",
    "andesitewardship_replay_window", "hecatonhexastylar_replay_window",
    "hecatontriacontastylar_replay_window", "astys_replay_window",
    "lotos_replay_window", "kanon_replay_window",
    "symbolon_replay_window", "sekos_replay_window",
    "bothros_replay_window",
    "basaltwardship_replay_window",
    "granitewardship_replay_window", "hecatondecastylar_replay_window",
    "hecatoneicosastylar_replay_window", "chora_replay_window",
    "kleros_replay_window", "thesmos_replay_window",
    "psephos_replay_window", "hieron_replay_window",
    "naiskos_replay_window",
    "saltmarshwardship_replay_window",
    "tidalwardship_replay_window", "enneacontastylar_replay_window",
    "hecatontastylar_replay_window", "polis_replay_window",
    "kome_replay_window", "peripatos_replay_window",
    "theatron_replay_window", "agora_replay_window",
    "temenos_replay_window",
    "marramwardship_replay_window",
    "samphirewardship_replay_window", "heptacontastylar_replay_window",
    "octacontastylar_replay_window", "demos_replay_window",
    "metoikia_replay_window", "loutron_replay_window",
    "gymnasium_replay_window", "xystus_replay_window",
    "stoa_replay_window",
    "hummockwardship_replay_window",
    "cattailwardship_replay_window", "pentacontastylar_replay_window",
    "hexacontastylar_replay_window", "ethnos_replay_window",
    "paroikia_replay_window", "elyaeothesium_replay_window",
    "schola_replay_window", "alveus_replay_window",
    "laconium_replay_window",
    "tussockwardship_replay_window",
    "reedmacewardship_replay_window", "enneadekastylar_replay_window",
    "icosastylar_replay_window", "genos_replay_window",
    "synoikia_replay_window", "conisterium_replay_window",
    "ephebeum_replay_window", "assarium_replay_window",
    "balneum_replay_window",
    "sedgewardship_replay_window",
    "rushwardship_replay_window", "heptadekastylar_replay_window",
    "octadekastylar_replay_window", "phratry_replay_window",
    "deme_replay_window", "eleothesium_replay_window",
    "heliocaminus_replay_window", "fornax_replay_window",
    "propnigeum_replay_window",
    "fordwardship_replay_window",
    "rakewardship_replay_window", "pentadekastylar_replay_window",
    "hexadekastylar_replay_window", "eupatridae_replay_window",
    "phyle_replay_window", "hypocaustum_replay_window",
    "suspensura_replay_window", "tubulatio_replay_window",
    "praefurnium_replay_window",
    "garthwardship_replay_window",
    "riggwardship_replay_window", "triskaidekastylar_replay_window",
    "tetradekastylar_replay_window", "demarchia_replay_window",
    "trittys_replay_window", "xystos_replay_window",
    "thermae_replay_window", "laconica_replay_window",
    "sudatoria_replay_window",
    "forcewardship_replay_window",
    "thwaitewardship_replay_window", "hendekastylar_replay_window",
    "dodekastylar_replay_window", "phratria_replay_window",
    "naucraria_replay_window", "sphairisterion_replay_window",
    "aleipterion_replay_window", "balaneion_replay_window",
    "vaporarium_replay_window",
    "keldwardship_replay_window",
    "pikewardship_replay_window", "enneadecastylar_replay_window",
    "decadecastylar_replay_window", "gerousia_replay_window",
    "synedrion_replay_window", "korukeion_replay_window",
    "elaiothesion_replay_window", "unctuarium_replay_window",
    "apodyterion_replay_window",
    "fellwardship_replay_window",
    "ghyllwardship_replay_window", "heptadecastylar_replay_window",
    "octadecastylar_replay_window", "koinonikon_replay_window",
    "agonotheteion_replay_window", "sphaeristerion_replay_window",
    "apodysterion_replay_window", "lavacrum_replay_window",
    "conisterion_replay_window",
    "beckwardship_replay_window",
    "rillwardship_replay_window", "pentadecastylar_replay_window",
    "hexadecastylar_replay_window", "metroon_replay_window",
    "choregeion_replay_window", "telesterion_replay_window",
    "apotheca_replay_window", "vinarium_replay_window",
    "olearium_replay_window",
    "combewardship_replay_window",
    "chinewardship_replay_window", "triskaidecastylar_replay_window",
    "tetradecastylar_replay_window", "prytaneum_replay_window",
    "propylaea_replay_window", "aerarium_replay_window",
    "horreum_replay_window", "granarium_replay_window",
    "pistrinum_replay_window",
    "fenwardship_replay_window",
    "tarnwardship_replay_window", "hendecastylar_replay_window",
    "dodecastylar_replay_window", "cryptoporticus_replay_window",
    "ambulacrum_replay_window", "sudatorium_replay_window",
    "elaeothesium_replay_window", "coryceum_replay_window",
    "pinacotheca_replay_window",
    "peatwardship_replay_window",
    "saltwardship_replay_window", "enneastylar_replay_window",
    "triacontastylar_replay_window", "ephebeion_replay_window",
    "konisterion_replay_window", "laconicum_replay_window",
    "destrictarium_replay_window", "unctorium_replay_window",
    "sphaeristerium_replay_window",
    "marshwardship_replay_window",
    "shoalwardship_replay_window", "octastylar_replay_window",
    "decastylar_replay_window", "gymnasion_replay_window",
    "palaestra_replay_window", "caldarium_replay_window",
    "tepidarium_replay_window", "frigidarium_replay_window",
    "apodyterium_replay_window",
    "coralwardship_replay_window",
    "jettywardship_replay_window", "tetrastylar_replay_window",
    "hexastylar_replay_window", "bombylios_replay_window",
    "odeion_replay_window", "exaleiptron_replay_window",
    "karchesion_replay_window", "kyathos_replay_window",
    "loutrophoros_replay_window",
    "tidewardship_replay_window",
    "reefwardship_replay_window", "distylar_replay_window",
    "amphistylar_replay_window", "kothon_replay_window",
    "ekklesiasterion_replay_window", "lagynos_replay_window",
    "guttus_replay_window", "askos_replay_window",
    "epichysis_replay_window",
    "beaconwardship_replay_window",
    "signalwardship_replay_window", "astylar_replay_window",
    "prostylar_replay_window", "kantharos_replay_window",
    "thesmotheke_replay_window", "psykter_replay_window",
    "mastos_replay_window", "olpe_replay_window",
    "kotyle_replay_window",
    "harborwardship_replay_window",
    "lighthousewardship_replay_window", "solenostyle_replay_window",
    "karyostyle_replay_window", "rhyton_replay_window",
    "pinakotheke_replay_window", "amphora_replay_window",
    "dinos_replay_window", "lekanis_replay_window",
    "skyphos_replay_window",
    "wallwardship_replay_window",
    "castlewardship_replay_window", "monostyle_replay_window",
    "tristyle_replay_window", "kylix_replay_window",
    "ecclesiasterion_replay_window", "krater_replay_window",
    "lebes_replay_window", "phiale_replay_window",
    "pelike_replay_window",
    "crenelwardship_replay_window",
    "merlonwardship_replay_window", "pentastyle_replay_window",
    "amphiprostyle_replay_window", "aryballos_replay_window",
    "prytaneion_replay_window", "oinochoe_replay_window",
    "pyxidion_replay_window", "kernos_replay_window",
    "stamnos_replay_window",
    "covertwaywardship_replay_window",
    "escarpwardship_replay_window", "heptastyle_replay_window",
    "enneastyle_replay_window", "lekythos_replay_window",
    "bouleuterion_replay_window", "tablinum_replay_window",
    "alabastron_replay_window", "thymiaterion_replay_window",
    "hydria_replay_window",
    "crownworkwardship_replay_window",
    "counterguardwardship_replay_window", "distyle_replay_window",
    "systyle_replay_window", "tholos_replay_window",
    "pyxis_replay_window", "loculus_replay_window",
    "cista_replay_window", "turibulum_replay_window",
    "situla_replay_window",
    "bermwardship_replay_window",
    "moatwardship_replay_window", "octastyle_replay_window",
    "tetrastyle_replay_window", "synthronon_replay_window",
    "aedicula_replay_window", "capsarium_replay_window",
    "scrinium_replay_window", "navicella_replay_window",
    "aspergillum_replay_window",
    "tenaillonwardship_replay_window",
    "faussebrayewardship_replay_window", "dipteros_replay_window",
    "prostyle_replay_window", "cathedra_replay_window",
    "sacellum_replay_window", "chartularium_replay_window",
    "tabularium_replay_window", "thuribulum_replay_window",
    "aspersory_replay_window",
    "hornworkwardship_replay_window",
    "coveredwaywardship_replay_window", "peripteros_replay_window",
    "prostas_replay_window", "ambo_replay_window",
    "adyton_replay_window", "librarium_replay_window",
    "vestiarium_replay_window", "incensarium_replay_window",
    "aspersorium_replay_window")


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)


def _setup(tmp_path, keyed=False, monkeypatch=None,
           configured=False):
    if keyed or configured:
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_KEY", KEY.decode())
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True)
    if configured:
        log = tmp_path / "b" / "append.log"
        log.parent.mkdir(parents=True)
        os.chmod(log.parent, 0o700)
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH",
            str(log))
        rec = tmp_path / "c" / "receipts"
        rec.mkdir(parents=True)
        os.chmod(rec, 0o700)
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH",
            str(rec) + "/")
    journal.publish_files(d, [("a.json", b"v1")])
    tx = journal.publish_files(d, [("a.json", b"v2")])
    for i in range(5):
        journal.publish_files(
            d, [(f"{chr(98 + i)}.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx.seq,
            "publish_head": tx.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    return pre, post, st, tx


def _forge(st, **edit):
    fake = dict(st, **edit)
    fake["status_generation"] = hashlib.sha256(
        json.dumps(
            {k: fake.get(k) for k in
             journal._STATUS_GENERATION_KEYS},
            sort_keys=True,
            separators=(",", ":")).encode()
    ).hexdigest()
    return fake


def _check(pre, post, st, trusts=TRUSTS):
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in trusts:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
    return info



def test_coherence163_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence163_genuine_configured(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, monkeypatch=monkeypatch,
        configured=True)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None, refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)


def test_coherence163_genuine_configured_shapes(
        tmp_path, monkeypatch):
    # Configured genesis, migration wiring before the
    # anchoring publish, receipt unwired after seen:
    # genuine producer shapes (breaker witness88).
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_KEY", KEY.decode())
    def _wire(base):
        log = base / "b" / "append.log"
        log.parent.mkdir(parents=True)
        os.chmod(log.parent, 0o700)
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH",
            str(log))
        rec = base / "c" / "receipts"
        rec.mkdir(parents=True)
        os.chmod(rec, 0o700)
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH",
            str(rec) + "/")
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1, "publish_head": "b" * 64}
    base = tmp_path / "cg"
    d = base / "a" / "pub"
    d.mkdir(parents=True)
    _wire(base)
    _check(pre, post, journal.anchor_status(d))
    base = tmp_path / "mig"
    d = base / "a" / "pub"
    d.mkdir(parents=True)
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH")
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH")
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("b.json", b"v2")])
    _wire(base)
    _check(pre, post, journal.anchor_status(d))
    base = tmp_path / "unwired"
    d = base / "a" / "pub"
    d.mkdir(parents=True)
    _wire(base)
    for i in range(3):
        journal.publish_files(d, [(f"f{i}.json", b"v")])
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH")
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH")
    _check(pre, post, journal.anchor_status(d))


def test_coherence163_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence163_genuine_pruned(
        tmp_path, monkeypatch):
    monkeypatch.setattr(
        journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "p" / "pub"
    d.mkdir(parents=True)
    for i in range(21):
        journal.publish_files(
            d, [(f"f{i}.json", b"v")])
    st = journal.anchor_status(d)
    assert st["pruned_segments"], st
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence163_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"append_receipt_anchored_lag": 1},
        {"seen_name_hashes": []},
        {"append_witness_domain": "banana"},
        {"append_receipt_domain": "banana"},
        {"ancestor_placement_at_seq": 999},
        {"repair_keys_hash": "b" * 64},
        {"identical_copy_window": "banana"},
        {"legacy_prefix_bound_entries": 1},
        {"append_receipt_migration_window": "banana"},
        {"pruned_bloom_fp_estimate": 0.5},
        {"alarms": []},
        {"alarms": st["alarms"] + st["alarms"][:1]},
        {"repair_head": st["repair_keys_hash"]},
        {"seen_name_hashes":
            [[]] + st["seen_name_hashes"][1:]},
        {"pre7_rotation_due": True},
        {"alarms": ["Bad Alarm!"]},
        {"append_witness_domain": "earned_Bad!"},
        {"append_receipt_domain": "earned_Bad!"},
        {"ancestor_placement_at_seq": 5,
         "ancestor_placement_weakened_at_seq": 1},
        {"legacy_prefix_bound_entries": 999},
        {"alarms": ["bad__alarm"]},
        {"alarms": ["_bad_alarm"]},
        {"alarms": ["ab"]},
        {"append_witness_domain": "earned_no_suffix"},
        {"append_receipt_domain": "earned_no_suffix"},
        {"append_witness_checkpoint_entries": 9999},
        {"anchor_mode": "a++b"},
        {"anchor_mode": "+ab"},
        {"state_auth": "Bad Auth!"},
        {"legacy_prefix_bound_entries": st["seq"] + 1},
        {"append_witness_domain":
            "disclosure_bad..x_named_not_proof"},
        {"append_receipt_domain":
            "disclosure_bad.-x_named_not_proof"},
        {"append_witness_domain":
            "disclosure_bad._x_named_not_proof"},
        {"anchor_mode": "anchored::x"},
        {"anchor_mode": "anchored:+x"},
        {"anchor_mode": "anchored[+x]"},
        {"anchor_mode": "anchored[-x]"},
        {"anchor_mode": ":anchored"},
        {"state_auth": "hmac--sha256"},
        {"state_auth": "+hmac-sha256"},
        {"state_auth": "hmac-sha256+"},
        {"append_receipt_writes": st["seq"] + 5},
        {"append_witness_checkpoint_tail":
            st["seen_txids"][0]
            if st.get("seen_txids") else "c" * 64},)
    for edit in edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(st, **edit),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), (edit, info)


def test_coherence163_forged_disjoint_seen(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits=[]
    if st.get("seen_txids"):
        edits.append({"repair_head": st["seen_txids"][0]})
        edits.append({"status_generation": st["seen_txids"][0]})
    if st.get("seen_name_hashes"):
        edits.append({"repair_head": st["seen_name_hashes"][0]})
    assert edits, st
    for edit in edits:
        # status_generation edit is overwritten by _forge recompute; skip that shape
        if "status_generation" in edit:
            continue
        _a,_r,info=journal.anchor_record_seq_check(pre,post,_forge(st,**edit),keyed=False,authenticated=False)
        assert any("incoherent" in info[k] for k in TRUSTS),(edit,info)

def test_coherence163_junk_absent_blocked(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    for status in ("junk", None):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status)
        assert refusal
        for k in TRUSTS:
            assert "missing_or_junk" in info[k], \
                (k, info[k])
    fake = copy.deepcopy(st)
    for k in FIELDS:
        fake.pop(k, None)
    fake = _forge(fake)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert "missing_or_junk" in info[k], \
            (k, info[k])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN",
        "junk")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal
    for k in TRUSTS:
        assert info[k] == VOID, k
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN")
    for bad in ("x", "", [], 0):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, blocked=bad),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k] == VOID, (k, bad)


def test_coherence163_keyed_and_early(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True)
    for k in TRUSTS:
        assert info[k] == (
            "coherent_named_hmac_keyed_"
            "generation"), (k, info[k])
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True,
            require_external_anchor=True)
    assert refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])


def test_coherence163_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__

    class BoomBool(int):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = int.__hash__

    for field in FIELDS:
        for junk in (Boom("junk"), BoomBool(1),
                     True):
            _a, _r, info = \
                journal.anchor_record_seq_check(
                    pre, post,
                    _forge(st, **{field: junk}),
                    keyed=False,
                    authenticated=False)
            for k in TRUSTS:
                assert info[k], (field, k)


def test_coherence163_behind_heal_genuine(
        tmp_path, monkeypatch):
    # Configured, unwire+publish, rewire: genuine
    # behind-heal lag 0 chain==head must be coherent
    # on witness87-99 trusts (not incoherent).
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_KEY", KEY.decode())
    base = tmp_path / "bh"
    d = base / "a" / "pub"
    d.mkdir(parents=True)
    log = base / "b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    rec = base / "c" / "receipts"
    rec.mkdir(parents=True)
    os.chmod(rec, 0o700)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH",
        str(log))
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH",
        str(rec) + "/")
    for i in range(3):
        journal.publish_files(d, [(f"f{i}.json", b"v")])
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH")
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH")
    journal.publish_files(d, [("g.json", b"v")])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH",
        str(log))
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH",
        str(rec) + "/")
    st = journal.anchor_status(d)
    assert st["append_receipt"] == \
        "configured_behind_heal_owed", st
    assert st["append_receipt_anchored_lag"] in (0, 1)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
    older = [k for k in info
             if k.endswith(
                 "conjunction_coherence_trust")
             and "incoherent" in info[k]]
    assert not older, older


def test_coherence163_forged_pruned_bloom_disjoint(
        tmp_path, monkeypatch):
    monkeypatch.setattr(
        journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "pb" / "pub"
    d.mkdir(parents=True)
    for i in range(21):
        journal.publish_files(
            d, [(f"f{i}.json", b"v")])
    st = journal.anchor_status(d)
    assert st["pruned_segments"], st
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)
    seg0 = st["pruned_segments"][0]
    edits = []
    for bloom in ("f" * 4096, "0" * 4096,
                  "z" * 4096, "abc"):
        segs = copy.deepcopy(st["pruned_segments"])
        segs[0]["txid_bloom"] = bloom
        edits.append({"pruned_segments": segs})
    names = []
    for seg in st["pruned_segments"]:
        names += seg.get("name_hashes") or []
        for e in seg.get("entries") or []:
            names += e.get("name_hashes") or []
    if names:
        edits.append({"repair_head": names[0]})
        edits.append(
            {"append_receipt_chain": names[0],
             "append_receipt_head_hash": names[0]})
    if seg0.get("head"):
        edits.append(
            {"append_witness_checkpoint_tail":
                seg0["head"]})
    assert edits
    for edit in edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(st, **edit),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), (edit, info)

def test_coherence163_forged_new_shapes(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"alarms": ["1bad_alarm"]},
        {"alarms": ["bad_alarm1"]},
        {"append_witness_domain":
            "disclosure_Bad_named_not_proof"},
        {"append_receipt_domain":
            "disclosure_Bad_named_not_proof"},
        {"append_witness_domain":
            "disclosure_x_named_named_not_proof"},
        {"append_receipt_domain":
            "earned_earned_x_named"},
        {"anchor_mode": "anchored:x"},
        {"anchor_mode": "pre:anchored"},
        {"anchor_mode": "anchored+pre:a:b"},
        {"anchor_mode": "anchored[hmac:sha]"},
        {"anchor_mode": "anchored[junk]"},
        {"state_auth": "hmac_+sha256"},
        {"state_auth": "hmac+_sha256"},)
    for edit in edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(st, **edit),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), (edit, info)
    # Cross-entry segment disjointness (pruned shape).
    monkeypatch.setattr(
        journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "x96" / "pub"
    d.mkdir(parents=True)
    for i in range(21):
        journal.publish_files(
            d, [(f"f{i}.json", b"v")])
    pst = journal.anchor_status(d)
    assert pst["pruned_segments"], pst
    _check(pre, post, pst)
    seg_edits = []
    segs = copy.deepcopy(pst["pruned_segments"])
    ent = segs[0]["entries"][0]
    segs[0]["name_hashes"] = sorted(set(
        (segs[0].get("name_hashes") or [])
        + [ent["txid_sha256"]]))
    seg_edits.append(segs)
    segs = copy.deepcopy(pst["pruned_segments"])
    other = None
    for seg in segs:
        for e in seg.get("entries") or []:
            if e is not segs[0]["entries"][0]:
                other = e
    if other is not None:
        e0 = segs[0]["entries"][0]
        e0["name_hashes"] = sorted(set(
            (e0.get("name_hashes") or [])
            + [other["txid_sha256"]]))
        seg_edits.append(segs)
    segs = copy.deepcopy(pst["pruned_segments"])
    names = []
    for seg in segs:
        for e in seg.get("entries") or []:
            names += e.get("name_hashes") or []
    if names:
        segs[-1]["commit"] = names[0]
        seg_edits.append(segs)
    segs = copy.deepcopy(pst["pruned_segments"])
    segs[0]["count"] = "junk"
    seg_edits.append(segs)
    assert len(seg_edits) >= 3
    for segs in seg_edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post,
            _forge(pst, pruned_segments=segs),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), info


def test_coherence163_forged_repeat_union(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"alarms": ["bad_bad_alarm"]},
        {"append_witness_domain":
            "disclosure_x_x_named_not_proof"},
        {"append_receipt_domain":
            "disclosure_fstype_fstype_named_not_proof"},
        {"append_witness_domain":
            "disclosure_not_not_named_not_proof"},
        {"anchor_mode":
            "anchored_anchored[hmac-sha256]"},
        {"state_auth": "hmac_hmac_sha256"},)
    for edit in edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(st, **edit),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), (edit, info)
    monkeypatch.setattr(
        journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "x163" / "pub"
    d.mkdir(parents=True)
    for i in range(21):
        journal.publish_files(
            d, [(f"f{i}.json", b"v")])
    pst = journal.anchor_status(d)
    assert len(pst["pruned_segments"]) >= 2, pst
    _check(pre, post, pst)
    seg_edits = []
    # commit duplicated across segments
    segs = copy.deepcopy(pst["pruned_segments"])
    if segs[0].get("commit"):
        segs[1]["commit"] = segs[0]["commit"]
        seg_edits.append(segs)
    # segment head duplicated across segments
    segs = copy.deepcopy(pst["pruned_segments"])
    if segs[0].get("head"):
        segs[1]["head"] = segs[0]["head"]
        seg_edits.append(segs)
    # snames union drop and superset
    segs = copy.deepcopy(pst["pruned_segments"])
    if segs[0].get("name_hashes"):
        segs[0]["name_hashes"] = \
            segs[0]["name_hashes"][1:]
        seg_edits.append(segs)
    segs = copy.deepcopy(pst["pruned_segments"])
    segs[0]["name_hashes"] = sorted(set(
        (segs[0].get("name_hashes") or [])
        + ["d" * 64]))
    seg_edits.append(segs)
    # entries/heads count mismatch under bloom
    segs = copy.deepcopy(pst["pruned_segments"])
    if segs[0].get("entries"):
        segs[0]["entries"] = \
            segs[0]["entries"] + \
            [copy.deepcopy(segs[0]["entries"][0])]
        seg_edits.append(segs)
    assert len(seg_edits) >= 4, seg_edits
    for segs in seg_edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post,
            _forge(pst, pruned_segments=segs),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), info


def test_coherence163_forged_phrase_none(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"alarms": ["bad_alarm_bad_alarm"]},
        {"append_witness_domain":
            "disclosure_named_not_proof_"
            "named_not_proof"},
        {"append_receipt_domain":
            "disclosure_named_not_proof_"
            "named_not_proof"},
        {"anchor_mode":
            "anchored[hmac-sha256][hmac-sha256]"},
        {"anchor_mode":
            "anchored[hmac-sha256]"
            "[unauthenticated_no_key]"},
        {"state_auth": "hmac_sha256_hmac_sha256"},)
    for edit in edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(st, **edit),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), (edit, info)
    monkeypatch.setattr(
        journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "x163" / "pub"
    d.mkdir(parents=True)
    for i in range(21):
        journal.publish_files(
            d, [(f"f{i}.json", b"v")])
    pst = journal.anchor_status(d)
    assert pst["pruned_segments"], pst
    assert pst["pruned_segments"][0]["count"] == 1
    _check(pre, post, pst)
    seg_edits = []
    segs = copy.deepcopy(pst["pruned_segments"])
    segs[0]["name_hashes"] = None
    seg_edits.append(segs)
    segs = copy.deepcopy(pst["pruned_segments"])
    segs[0]["entries"][0]["name_hashes"] = None
    seg_edits.append(segs)
    segs = copy.deepcopy(pst["pruned_segments"])
    segs[0]["heads"] = None
    seg_edits.append(segs)
    segs = copy.deepcopy(pst["pruned_segments"])
    segs[0]["entries"] = None
    seg_edits.append(segs)
    for segs in seg_edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post,
            _forge(pst, pruned_segments=segs),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), info

def test_coherence163_forged_word_proof_none_dup(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"alarms": ["bad_alarm_x_bad_alarm"]},
        {"append_witness_domain":
            "disclosure_named_not_proof_x_"
            "named_not_proof"},
        {"append_receipt_domain":
            "disclosure_named_not_proof_x_"
            "named_not_proof"},
        {"anchor_mode":
            "anchored+[hmac-sha256]"},
        {"anchor_mode":
            "[hmac-sha256]anchored"},
        {"anchor_mode":
            "anchored[hmac-sha256]junk"},
        {"state_auth":
            "hmac_sha256_x_hmac_sha256"},
        {"alarms": ["bad_alarm_x_bad"]},
        {"append_witness_domain":
            "disclosure_proof_x_named_not_proof"},
        {"append_receipt_domain":
            "disclosure_proof_x_named_not_proof"},
        {"anchor_mode": "anchored+anchored"},
        {"state_auth": "hmac_sha256_x_hmac"},
        {"append_witness_domain":
            "disclosure_named_x_named_not_proof"},
        {"append_receipt_domain":
            "disclosure_named_x_named_not_proof"},
        {"anchor_mode":
            "anchored[hmac-sha256]+anchored"
            "[unauthenticated_no_key]"},)
    for edit in edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(st, **edit),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), (edit, info)
    monkeypatch.setattr(
        journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "x163b" / "pub"
    d.mkdir(parents=True)
    for i in range(21):
        journal.publish_files(
            d, [(f"f{i}.json", b"v")])
    pst = journal.anchor_status(d)
    assert pst["pruned_segments"], pst
    _check(pre, post, pst)
    seg_edits = []
    # merged dress: name_hashes None, count>1,
    # entries valid (duplicate entry, count bumped
    # via upto_seq kept coherent by other trusts
    # or not -- new99 must name incoherent)
    segs = copy.deepcopy(pst["pruned_segments"])
    if len(segs) >= 2:
        a, b = segs[0], segs[1]
        merged = dict(b)
        merged["count"] = a["count"] + b["count"]
        merged["entries"] = (
            (a.get("entries") or [])
            + (b.get("entries") or []))
        merged["heads"] = (
            (a.get("heads") or [])
            + (b.get("heads") or []))
        merged["name_hashes"] = None
        seg_edits.append([merged] + segs[2:])
    # duplicate heads within a segment
    segs = copy.deepcopy(pst["pruned_segments"])
    for seg in segs:
        if type(seg.get("heads")) is list \
                and len(seg["heads"]) >= 2:
            seg["heads"][0] = seg["heads"][-1]
            seg_edits.append(segs)
            break
    # heads/entries/head None under name list
    for _k in ("heads", "entries", "head"):
        segs = copy.deepcopy(pst["pruned_segments"])
        if segs[0].get("name_hashes"):
            segs[0][_k] = None
            seg_edits.append(segs)
    # heads last != head
    segs = copy.deepcopy(pst["pruned_segments"])
    if segs[0].get("heads"):
        segs[0]["heads"][-1] = "e" * 64
        seg_edits.append(segs)
    for _pair in (("entries", "name_hashes"),
                  ("heads", "name_hashes"),
                  ("head", "name_hashes")):
        segs = copy.deepcopy(pst["pruned_segments"])
        for _k in _pair:
            segs[0][_k] = None
        seg_edits.append(segs)
    assert len(seg_edits) >= 2, seg_edits
    for segs in seg_edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post,
            _forge(pst, pruned_segments=segs),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), info


def test_coherence163_forged_new_clauses(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"append_witness_domain":
            "disclosure_owed_owed_named_not_proof"},
        {"append_receipt_domain":
            "disclosure_x_disclosure_named_not_proof"},
        {"append_witness_domain":
            "earned_x_earned_named"},
        {"append_receipt_domain":
            "earned_owed_owed_named"},
        {"anchor_mode":
            "anchored[hmac-sha256]+pre:anchored"},
        {"state_auth": "hmac_sha256_x_hmac"},
        {"state_auth": "unauthenticated_x_unauthenticated"},
        {"state_auth": "authenticated_x_authenticated"},)
    for edit in edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(st, **edit),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), (edit, info)
    monkeypatch.setattr(
        journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "x163" / "pub"
    d.mkdir(parents=True)
    for i in range(21):
        journal.publish_files(
            d, [(f"f{i}.json", b"v")])
    pst = journal.anchor_status(d)
    assert pst["pruned_segments"], pst
    _check(pre, post, pst)
    # deep nested extra-field hex equal to seen txid,
    # repair head, and receipt chain respectively
    targets = []
    if pst.get("seen_txids"):
        targets.append(pst["seen_txids"][0])
    if pst.get("repair_head"):
        targets.append(pst["repair_head"])
    if type(pst.get("append_receipt_chain")) is str \
            and len(pst["append_receipt_chain"]) == 64:
        targets.append(pst["append_receipt_chain"])
    assert targets, pst
    for target in targets:
        segs = copy.deepcopy(pst["pruned_segments"])
        segs[0]["extra_nested"] = {"deep": [[target]]}
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post,
            _forge(pst, pruned_segments=segs),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), info
    # random nested hex control stays coherent on
    # the segment-nested trust scope checks that
    # only forbid named disjoint sets
    segs = copy.deepcopy(pst["pruned_segments"])
    segs[0]["extra_nested"] = {"deep": [["d" * 64]]}
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(pst, pruned_segments=segs),
        keyed=False, authenticated=False)
    assert info[TRUSTS[1]].startswith(
        "coherent_named_"), info[TRUSTS[1]]


def test_coherence163_forged_new_clauses163(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"alarms": ["append_x_append_witness"]},
        {"alarms": ["owed_x_owed_alarm"]},
        {"alarms": ["unverified_x_unverified"]},
        {"append_witness_domain":
            "disclosure_root_x_root_named_not_proof"},
        {"append_receipt_domain":
            "disclosure_separated_x_separated_named"},
        {"append_witness_domain":
            "unconfigured_x_unconfigured_named"},
        {"append_receipt_domain":
            "disclosure_after_x_after_named_not_proof"},
        {"append_receipt_domain":
            "disclosure_seen_x_seen_named_not_proof"},
        {"restore_scope":
            "default_x_default_restore_unprotected"},
        {"restore_scope_bound":
            "none_x_none_restore_unprotected"},
        {"restore_ancestor_placement":
            "none_x_none_weak_scope"},
        {"ancestor_placement_attestation":
            "none_x_none_disclosure_only"},
        {"repair_chain": "genesis_x_genesis_base"},
        {"state_auth": "unauthenticated_no_key_x_key"},
        {"state_auth": "hmac_sha256_legacy_x_legacy"},
        {"state_auth": "hmac_sha256_state_x_state"},
        {"legacy_loc": "no_x_no_legacy_prefix"},
        {"pre7_pruned_tombstone_keys":
            "none_x_none_searchable"},)
    for edit in edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(st, **edit),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), (edit, info)
    monkeypatch.setattr(
        journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "x163" / "pub"
    d.mkdir(parents=True)
    for i in range(21):
        journal.publish_files(
            d, [(f"f{i}.json", b"v")])
    pst = journal.anchor_status(d)
    assert pst["pruned_segments"], pst
    _check(pre, post, pst)
    # segment extra-nested hex equal to repair/chain/
    # tail/generation targets; checkpoint-nested hex
    # equal to chain/repair targets
    targets = []
    for k in ("repair_head", "repair_keys_hash",
              "append_receipt_chain",
              "append_witness_checkpoint_tail"):
        v = pst.get(k)
        if type(v) is str and len(v) == 64:
            targets.append(v)
    assert targets, pst
    for target in targets:
        segs = copy.deepcopy(pst["pruned_segments"])
        segs[0]["extra_nested"] = {"deep": [[target]]}
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post,
            _forge(pst, pruned_segments=segs),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), info
    for target in targets:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(
                pst,
                append_witness_checkpoint_entries=
                {"deep": [[target]]}),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), info
    # random nested hex control coherent on segment trust
    segs = copy.deepcopy(pst["pruned_segments"])
    segs[0]["extra_nested"] = {"deep": [["d" * 64]]}
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(pst, pruned_segments=segs),
        keyed=False, authenticated=False)
    assert info[TRUSTS[1]].startswith(
        "coherent_named_"), info[TRUSTS[1]]


def test_coherence163_forged_new_clauses163b(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"alarms": ["earned_x_earned_witness"]},
        {"alarms": ["domain_x_domain_alarm"]},
        {"alarms": ["placement_x_placement_alarm"]},
        {"append_witness_domain":
            "disclosure_witness_x_witness_named_not_proof"},
        {"append_receipt_domain":
            "disclosure_receipt_x_receipt_named"},
        {"append_witness_domain":
            "disclosure_append_x_append_named_not_proof"},
        {"append_receipt_domain":
            "disclosure_ancestor_x_ancestor_named_not_proof"},
        {"append_receipt_domain":
            "disclosure_placement_x_placement_named_not_proof"},
        {"restore_ancestor_placement":
            "ancestor_x_ancestor_weak_scope"},
        {"ancestor_placement_attestation":
            "earned_x_earned_attested_only"},
        {"repair_chain": "window_x_window_base"},
        {"repair_chain": "anchor_x_anchor_named"},
        {"state_auth": "hmac_earned_x_earned"},
        {"state_auth": "hmac_current_x_current"},
        {"state_auth": "hmac_domain_x_domain"})
    for edit in edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(st, **edit),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), (edit, info)
    monkeypatch.setattr(
        journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "x163" / "pub"
    d.mkdir(parents=True)
    for i in range(21):
        journal.publish_files(
            d, [(f"f{i}.json", b"v")])
    pst = journal.anchor_status(d)
    assert pst["pruned_segments"], pst
    _check(pre, post, pst)
    targets = []
    for k in ("repair_head",
              "repair_chain_digest",
              "append_receipt_chain"):
        v = pst.get(k)
        if type(v) is str and len(v) == 64:
            targets.append(v)
    assert targets, pst
    for target in targets:
        segs = copy.deepcopy(pst["pruned_segments"])
        segs[0]["extra_nested"] = {"deep": [[target]]}
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post,
            _forge(pst, pruned_segments=segs),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), info
    for target in targets:
        for _field in ("append_witness_domain",
                       "append_receipt_domain",
                       "restore_ancestor_placement",
                       "ancestor_placement_attestation"):
            _a, _r, info = journal.anchor_record_seq_check(
                pre, post, _forge(
                    pst,
                    **{_field:
                       {"deep": [[target]]}}),
                keyed=False, authenticated=False)
            assert any("incoherent" in info[k]
                       for k in TRUSTS), (_field, info)
    segs = copy.deepcopy(pst["pruned_segments"])
    segs[0]["extra_nested"] = {"deep": [["d" * 64]]}
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(pst, pruned_segments=segs),
        keyed=False, authenticated=False)
    assert info[TRUSTS[1]].startswith(
        "coherent_named_"), info[TRUSTS[1]]

def test_coherence163_forged_new_clauses163c(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"alarms": ["dioritewardship_x_dioritewardship_alarm"]},
        {"alarms": ["pegmatitewardship_x_pegmatitewardship_alarm"]},
        {"alarms": ["tonalitewardship_x_tonalitewardship_alarm"]},
        {"append_witness_domain":
            "disclosure_hecatonheptacontastylar_x_hecatonheptacontastylar_named"},
        {"append_receipt_domain":
            "disclosure_hecatonoctacontastylar_x_hecatonoctacontastylar_named"},
        {"append_witness_domain":
            "disclosure_isegoria_x_isegoria_named"},
        {"restore_ancestor_placement":
            "hecatonheptacontastylar_x_hecatonheptacontastylar_weak_scope"},
        {"ancestor_placement_attestation":
            "isegoria_x_isegoria_disclosure_only"},
        {"repair_chain": "hecatonheptacontastylar_x_hecatonheptacontastylar_base"},
        {"repair_chain": "hecatonoctacontastylar_x_hecatonoctacontastylar_base"},
        {"state_auth": "hmac_hecatonheptacontastylar_x_hecatonheptacontastylar"},
        {"state_auth": "hmac_hecatonoctacontastylar_x_hecatonoctacontastylar"})
    for edit in edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(st, **edit),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), (edit, info)
    # nested hex in replay/rollback/window fields equal
    # to chain target must incohere some trust
    target = st.get("append_receipt_chain")
    if type(target) is str and len(target) == 64:
        for field in ("coordinated_snapshot_replay",
                      "receipt_rollback_window",
                      "post_final_window",
                      "identical_copy_window",
                      "snapshot_replay_window",
                      "rollback_replay_window",
                      "migration_replay_window",
                      "checkpoint_replay_window",
                      "anchor_replay_window",
                      "tail_replay_window",
                      "head_replay_window",
                      "segment_replay_window",
                      "repair_replay_window",
                      "generation_replay_window",
                      "legacy_replay_window",
                      "bloom_replay_window",
                      "custody_replay_window",
                      "embargo_replay_window",
                      "quarantine_replay_window",
                      "sequester_replay_window",
                      "vault_replay_window",
                      "ledger_replay_window",
                      "journal_replay_window",
                      "publish_replay_window",
                      "witness_replay_window",
                      "receipt_replay_window",
                      "placement_replay_window",
                      "attestation_replay_window",
                      "forfeiture_replay_window",
                      "garnishment_replay_window",
                      "depot_replay_window",
                      "storehouse_replay_window",
                      "treasury_replay_window",
                      "depository_replay_window",
                      "audit_replay_window",
                      "forensic_replay_window",
                      "evidence_replay_window",
                      "provenance_replay_window",
                      "attachment_replay_window",
                      "injunction_replay_window",
                      "strongbox_replay_window",
                      "lockbox_replay_window",
                      "safekeeping_replay_window",
                      "custodian_replay_window",
                      "docket_replay_window",
                      "register_replay_window",
                      "chronicle_replay_window",
                      "annals_replay_window", "sequestration_replay_window",
    "conservatorship_replay_window", "coffer_replay_window",
    "stronghold_replay_window", "bullion_replay_window",
    "specie_replay_window", "ledgerbook_replay_window",
    "daybook_replay_window", "cartulary_replay_window",
    "formulary_replay_window", "custodianship_replay_window",
    "trusteeship_replay_window", "folio_replay_window",
    "codex_replay_window", "scroll_replay_window",
    "tablet_replay_window", "vellum_replay_window",
    "papyrus_replay_window", "stele_replay_window",
    "obelisk_replay_window", "wardship_replay_window", "tutelage_replay_window",
    "bifolium_replay_window", "rubric_replay_window",
    "colophon_replay_window", "marginalia_replay_window",
    "incunabulum_replay_window", "breviary_replay_window",
    "psalter_replay_window", "antiphonary_replay_window",
    "regentship_replay_window",
    "viceroyship_replay_window", "catchword_replay_window",
    "incipit_replay_window", "foliation_replay_window",
    "glossarium_replay_window", "gradual_replay_window",
    "hymnary_replay_window", "sacramentary_replay_window",
    "pontifical_replay_window",
    "bailiffship_replay_window",
    "sheriffship_replay_window", "flyleaf_replay_window",
    "headpiece_replay_window", "pagination_replay_window",
    "scholium_replay_window", "missal_replay_window",
    "responsorial_replay_window", "troparion_replay_window",
    "euchologion_replay_window",
    "reeveship_replay_window",
    "marshalship_replay_window", "endpaper_replay_window",
    "frontispiece_replay_window", "gathering_replay_window",
    "erratum_replay_window", "martyrology_replay_window",
    "vesperal_replay_window", "kontakion_replay_window",
    "horologion_replay_window",
    "seneschalship_replay_window",
    "beadleship_replay_window", "prologue_replay_window",
    "epilogue_replay_window", "appendix_replay_window",
    "addendum_replay_window", "hagiography_replay_window",
    "antiphonal_replay_window", "typikon_replay_window",
    "portiforium_replay_window",
    "chamberlainship_replay_window",
    "vergership_replay_window", "foreword_replay_window",
    "afterword_replay_window", "supplement_replay_window",
    "corrigendum_replay_window", "hymnography_replay_window",
    "cantatorium_replay_window", "ordinale_replay_window",
    "diurnale_replay_window",
    "portership_replay_window",
    "sextonship_replay_window", "preface_replay_window",
    "postscript_replay_window", "annexure_replay_window",
    "errata_replay_window", "psalmody_replay_window",
    "graduale_replay_window", "rituale_replay_window",
    "nocturnale_replay_window",
    "gatekeepership_replay_window",
    "doorwardship_replay_window", "introduction_replay_window",
    "conclusion_replay_window", "supplementum_replay_window",
    "addenda_replay_window", "hymnody_replay_window",
    "processional_replay_window", "benedictional_replay_window",
    "collectary_replay_window",
    "towerwardship_replay_window",
    "hallwardship_replay_window", "prooemium_replay_window",
    "peroration_replay_window", "additamentum_replay_window",
    "corrigenda_replay_window", "hymnarium_replay_window",
    "antiphonale_replay_window", "agiasmatarion_replay_window",
    "collectarium_replay_window",
    "keepwardship_replay_window",
    "courtwardship_replay_window", "praefatio_replay_window",
    "afterwordium_replay_window", "appendicium_replay_window",
    "emendanda_replay_window", "psalterium_replay_window",
    "responsoriale_replay_window", "benedictionarium_replay_window",
    "sacramentarium_replay_window",
    "bastionwardship_replay_window",
    "baileywardship_replay_window", "prolegomenon_replay_window",
    "epilogium_replay_window", "annexium_replay_window",
    "castiganda_replay_window", "cantualium_replay_window",
    "versicularium_replay_window", "euchologium_replay_window",
    "mysterium_replay_window",
    "citadelwardship_replay_window",
    "rampartwardship_replay_window", "porticulum_replay_window",
    "vestibulum_replay_window", "annexa_replay_window",
    "castigatorium_replay_window", "cantorium_replay_window",
    "versorium_replay_window", "eucharium_replay_window",
    "mystarium_replay_window",
    "fortresswardship_replay_window",
    "bulwarkwardship_replay_window", "propylaeum_replay_window",
    "atrium_replay_window", "appendicula_replay_window",
    "correctorium_replay_window", "chantorium_replay_window",
    "antiphonarium_replay_window", "liturgium_replay_window",
    "arcaniarium_replay_window",
    "barbicanwardship_replay_window",
    "redoubtwardship_replay_window", "peristyle_replay_window",
    "impluvium_replay_window", "lobulus_replay_window",
    "emendatorium_replay_window", "canticlearium_replay_window",
    "responsorium_replay_window", "sacrarium_replay_window",
    "secretarium_replay_window",
    "ravelinwardship_replay_window",
    "lunettewardship_replay_window", "colonnade_replay_window",
    "compluvium_replay_window", "auricula_replay_window",
    "correctarium_replay_window", "psalmodium_replay_window",
    "gradualium_replay_window", "reliquarium_replay_window",
    "sigillarium_replay_window",
    "tenaillewardship_replay_window",
    "caponierwardship_replay_window", "loggia_replay_window",
    "exedra_replay_window", "concha_replay_window",
    "repertorium_replay_window", "troparium_replay_window",
    "sequentiarium_replay_window", "chrismarium_replay_window",
    "pyxarium_replay_window",
    "counterscarpwardship_replay_window",
    "glaciswardship_replay_window", "hypostyle_replay_window",
    "pronaos_replay_window", "bema_replay_window",
    "opisthodomos_replay_window", "scriptorium_replay_window",
    "armarium_replay_window", "eucharistarium_replay_window",
    "ciborium_replay_window",
    "dioritewardship_replay_window",
    "pegmatitewardship_replay_window", "hecatonheptacontastylar_replay_window",
    "hecatonoctacontastylar_replay_window", "isegoria_replay_window",
    "proxenia_replay_window", "ephoreia_replay_window",
    "prytaneia_replay_window", "skytale_replay_window",
    "ostrakismos_replay_window",
    "trachytewardship_replay_window",
    "phonolitewardship_replay_window", "hecatonpentacontastylar_replay_window",
    "hecatonhexacontastylar_replay_window", "politeia_replay_window",
    "klerouchia_replay_window", "dikasterion_replay_window",
    "epimeleteia_replay_window", "tamieion_replay_window",
    "peribolos_replay_window",
    "rhyolitewardship_replay_window",
    "andesitewardship_replay_window", "hecatonhexastylar_replay_window",
    "hecatontriacontastylar_replay_window", "astys_replay_window",
    "lotos_replay_window", "kanon_replay_window",
    "symbolon_replay_window", "sekos_replay_window",
    "bothros_replay_window",
    "basaltwardship_replay_window",
    "granitewardship_replay_window", "hecatondecastylar_replay_window",
    "hecatoneicosastylar_replay_window", "chora_replay_window",
    "kleros_replay_window", "thesmos_replay_window",
    "psephos_replay_window", "hieron_replay_window",
    "naiskos_replay_window",
    "saltmarshwardship_replay_window",
    "tidalwardship_replay_window", "enneacontastylar_replay_window",
    "hecatontastylar_replay_window", "polis_replay_window",
    "kome_replay_window", "peripatos_replay_window",
    "theatron_replay_window", "agora_replay_window",
    "temenos_replay_window",
    "marramwardship_replay_window",
    "samphirewardship_replay_window", "heptacontastylar_replay_window",
    "octacontastylar_replay_window", "demos_replay_window",
    "metoikia_replay_window", "loutron_replay_window",
    "gymnasium_replay_window", "xystus_replay_window",
    "stoa_replay_window",
    "hummockwardship_replay_window",
    "cattailwardship_replay_window", "pentacontastylar_replay_window",
    "hexacontastylar_replay_window", "ethnos_replay_window",
    "paroikia_replay_window", "elyaeothesium_replay_window",
    "schola_replay_window", "alveus_replay_window",
    "laconium_replay_window",
    "tussockwardship_replay_window",
    "reedmacewardship_replay_window", "enneadekastylar_replay_window",
    "icosastylar_replay_window", "genos_replay_window",
    "synoikia_replay_window", "conisterium_replay_window",
    "ephebeum_replay_window", "assarium_replay_window",
    "balneum_replay_window",
    "sedgewardship_replay_window",
    "rushwardship_replay_window", "heptadekastylar_replay_window",
    "octadekastylar_replay_window", "phratry_replay_window",
    "deme_replay_window", "eleothesium_replay_window",
    "heliocaminus_replay_window", "fornax_replay_window",
    "propnigeum_replay_window",
    "fordwardship_replay_window",
    "rakewardship_replay_window", "pentadekastylar_replay_window",
    "hexadekastylar_replay_window", "eupatridae_replay_window",
    "phyle_replay_window", "hypocaustum_replay_window",
    "suspensura_replay_window", "tubulatio_replay_window",
    "praefurnium_replay_window",
    "garthwardship_replay_window",
    "riggwardship_replay_window", "triskaidekastylar_replay_window",
    "tetradekastylar_replay_window", "demarchia_replay_window",
    "trittys_replay_window", "xystos_replay_window",
    "thermae_replay_window", "laconica_replay_window",
    "sudatoria_replay_window",
    "forcewardship_replay_window",
    "thwaitewardship_replay_window", "hendekastylar_replay_window",
    "dodekastylar_replay_window", "phratria_replay_window",
    "naucraria_replay_window", "sphairisterion_replay_window",
    "aleipterion_replay_window", "balaneion_replay_window",
    "vaporarium_replay_window",
    "keldwardship_replay_window",
    "pikewardship_replay_window", "enneadecastylar_replay_window",
    "decadecastylar_replay_window", "gerousia_replay_window",
    "synedrion_replay_window", "korukeion_replay_window",
    "elaiothesion_replay_window", "unctuarium_replay_window",
    "apodyterion_replay_window",
    "fellwardship_replay_window",
    "ghyllwardship_replay_window", "heptadecastylar_replay_window",
    "octadecastylar_replay_window", "koinonikon_replay_window",
    "agonotheteion_replay_window", "sphaeristerion_replay_window",
    "apodysterion_replay_window", "lavacrum_replay_window",
    "conisterion_replay_window",
    "beckwardship_replay_window",
    "rillwardship_replay_window", "pentadecastylar_replay_window",
    "hexadecastylar_replay_window", "metroon_replay_window",
    "choregeion_replay_window", "telesterion_replay_window",
    "apotheca_replay_window", "vinarium_replay_window",
    "olearium_replay_window",
    "combewardship_replay_window",
    "chinewardship_replay_window", "triskaidecastylar_replay_window",
    "tetradecastylar_replay_window", "prytaneum_replay_window",
    "propylaea_replay_window", "aerarium_replay_window",
    "horreum_replay_window", "granarium_replay_window",
    "pistrinum_replay_window",
    "fenwardship_replay_window",
    "tarnwardship_replay_window", "hendecastylar_replay_window",
    "dodecastylar_replay_window", "cryptoporticus_replay_window",
    "ambulacrum_replay_window", "sudatorium_replay_window",
    "elaeothesium_replay_window", "coryceum_replay_window",
    "pinacotheca_replay_window",
    "peatwardship_replay_window",
    "saltwardship_replay_window", "enneastylar_replay_window",
    "triacontastylar_replay_window", "ephebeion_replay_window",
    "konisterion_replay_window", "laconicum_replay_window",
    "destrictarium_replay_window", "unctorium_replay_window",
    "sphaeristerium_replay_window",
    "marshwardship_replay_window",
    "shoalwardship_replay_window", "octastylar_replay_window",
    "decastylar_replay_window", "gymnasion_replay_window",
    "palaestra_replay_window", "caldarium_replay_window",
    "tepidarium_replay_window", "frigidarium_replay_window",
    "apodyterium_replay_window",
    "coralwardship_replay_window",
    "jettywardship_replay_window", "tetrastylar_replay_window",
    "hexastylar_replay_window", "bombylios_replay_window",
    "odeion_replay_window", "exaleiptron_replay_window",
    "karchesion_replay_window", "kyathos_replay_window",
    "loutrophoros_replay_window",
    "tidewardship_replay_window",
    "reefwardship_replay_window", "distylar_replay_window",
    "amphistylar_replay_window", "kothon_replay_window",
    "ekklesiasterion_replay_window", "lagynos_replay_window",
    "guttus_replay_window", "askos_replay_window",
    "epichysis_replay_window",
    "beaconwardship_replay_window",
    "signalwardship_replay_window", "astylar_replay_window",
    "prostylar_replay_window", "kantharos_replay_window",
    "thesmotheke_replay_window", "psykter_replay_window",
    "mastos_replay_window", "olpe_replay_window",
    "kotyle_replay_window",
    "harborwardship_replay_window",
    "lighthousewardship_replay_window", "solenostyle_replay_window",
    "karyostyle_replay_window", "rhyton_replay_window",
    "pinakotheke_replay_window", "amphora_replay_window",
    "dinos_replay_window", "lekanis_replay_window",
    "skyphos_replay_window",
    "wallwardship_replay_window",
    "castlewardship_replay_window", "monostyle_replay_window",
    "tristyle_replay_window", "kylix_replay_window",
    "ecclesiasterion_replay_window", "krater_replay_window",
    "lebes_replay_window", "phiale_replay_window",
    "pelike_replay_window",
    "crenelwardship_replay_window",
    "merlonwardship_replay_window", "pentastyle_replay_window",
    "amphiprostyle_replay_window", "aryballos_replay_window",
    "prytaneion_replay_window", "oinochoe_replay_window",
    "pyxidion_replay_window", "kernos_replay_window",
    "stamnos_replay_window",
    "covertwaywardship_replay_window",
    "escarpwardship_replay_window", "heptastyle_replay_window",
    "enneastyle_replay_window", "lekythos_replay_window",
    "bouleuterion_replay_window", "tablinum_replay_window",
    "alabastron_replay_window", "thymiaterion_replay_window",
    "hydria_replay_window",
    "crownworkwardship_replay_window",
    "counterguardwardship_replay_window", "distyle_replay_window",
    "systyle_replay_window", "tholos_replay_window",
    "pyxis_replay_window", "loculus_replay_window",
    "cista_replay_window", "turibulum_replay_window",
    "situla_replay_window",
    "bermwardship_replay_window",
    "moatwardship_replay_window", "octastyle_replay_window",
    "tetrastyle_replay_window", "synthronon_replay_window",
    "aedicula_replay_window", "capsarium_replay_window",
    "scrinium_replay_window", "navicella_replay_window",
    "aspergillum_replay_window",
    "tenaillonwardship_replay_window",
    "faussebrayewardship_replay_window", "dipteros_replay_window",
    "prostyle_replay_window", "cathedra_replay_window",
    "sacellum_replay_window", "chartularium_replay_window",
    "tabularium_replay_window", "thuribulum_replay_window",
    "aspersory_replay_window",
    "hornworkwardship_replay_window",
    "coveredwaywardship_replay_window", "peripteros_replay_window",
    "prostas_replay_window", "ambo_replay_window",
    "adyton_replay_window", "librarium_replay_window",
    "vestiarium_replay_window", "incensarium_replay_window",
    "aspersorium_replay_window"):
            _a, _r, info = journal.anchor_record_seq_check(
                pre, post, _forge(
                    st, **{field: {"deep": [[target]]}}),
                keyed=False, authenticated=False)
            assert any("incoherent" in info[k]
                       for k in TRUSTS), (field, info)
