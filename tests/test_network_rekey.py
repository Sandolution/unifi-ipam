"""A network that UniFi gives a new id keeps one VLAN row, with its ranges."""

from __future__ import annotations

import time
from dataclasses import replace

from app.sync import write_networks


def _rekeyed(networks):
    return [replace(n, unifi_id=f"new-{n.unifi_id}") for n in networks]


def _add_range(conn, vlan_id: int, name: str, start: str, end: str) -> None:
    conn.execute(
        "INSERT INTO ip_range (vlan_id, name, start_ip, end_ip) VALUES (?, ?, ?, ?)",
        (vlan_id, name, start, end),
    )


def test_new_id_takes_over_the_old_row(conn, networks):
    before = {r["subnet"]: r["id"] for r in conn.execute("SELECT id, subnet FROM vlan")}
    net = networks[0]
    vid = before[net.subnet]
    _add_range(conn, vid, "plan", net.gateway, net.gateway)
    conn.execute(
        "UPDATE device SET vlan_unifi_id = ? WHERE mac = (SELECT mac FROM device LIMIT 1)",
        (net.unifi_id,),
    )
    with conn:
        write_networks(conn, _rekeyed(networks))

    rows = conn.execute("SELECT id, unifi_id, subnet FROM vlan").fetchall()
    assert len(rows) == len(networks)
    assert {r["subnet"]: r["id"] for r in rows} == before
    assert all(r["unifi_id"].startswith("new-") for r in rows)
    assert conn.execute("SELECT vlan_id FROM ip_range WHERE name = 'plan'").fetchone()[0] == vid
    assert not conn.execute(
        "SELECT 1 FROM device WHERE vlan_unifi_id = ?", (net.unifi_id,)
    ).fetchall()


def test_existing_duplicates_are_merged(conn, networks):
    net = networks[0]
    old = conn.execute("SELECT id FROM vlan WHERE unifi_id = ?", (net.unifi_id,)).fetchone()[0]
    _add_range(conn, old, "plan", net.gateway, net.gateway)
    conn.execute(
        "INSERT INTO check_ignore (kind, subject, created) VALUES ('dup', ?, ?)",
        (f"{old}:{net.gateway}", int(time.time())),
    )
    # An older sync already wrote the new id as a second row, before this fix.
    conn.execute(
        "INSERT INTO vlan (unifi_id, name, vlan_tag, subnet, gateway) VALUES (?, ?, ?, ?, ?)",
        (f"new-{net.unifi_id}", net.name, net.vlan_tag, net.subnet, net.gateway),
    )
    dup = conn.execute("SELECT max(id) FROM vlan").fetchone()[0]
    conn.execute(
        "INSERT INTO check_ignore (kind, subject, created) VALUES ('dup', ?, ?)",
        (f"{dup}:{net.gateway}", int(time.time())),
    )
    with conn:
        write_networks(conn, _rekeyed(networks))

    rows = conn.execute("SELECT id FROM vlan WHERE subnet = ?", (net.subnet,)).fetchall()
    assert [r["id"] for r in rows] == [old]
    assert conn.execute("SELECT vlan_id FROM ip_range WHERE name = 'plan'").fetchone()[0] == old
    subjects = [r[0] for r in conn.execute("SELECT subject FROM check_ignore")]
    assert subjects == [f"{old}:{net.gateway}"]


def test_unchanged_ids_change_nothing(conn, networks):
    before = conn.execute("SELECT * FROM vlan ORDER BY id").fetchall()
    with conn:
        write_networks(conn, networks)
    assert [tuple(r) for r in conn.execute("SELECT * FROM vlan ORDER BY id")] == [
        tuple(r) for r in before
    ]
