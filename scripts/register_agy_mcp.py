#!/usr/bin/env python3
"""Registra MCP2P en Antigravity igual que el botón «Registrar MCP2P en Antigravity», sin pasar por el diálogo nativo.

Por defecto SOLO MUESTRA lo que haría. Con `--apply`:
  1. escribe/actualiza la entrada `mcp2p` en ~/.gemini/config/mcp_config.json (copia `.mcp2p.bak` la primera vez;
     reemplaza la entrada manual antigua si existe),
  2. registra la sección `mcp2p` de hooks en ~/.gemini/config/hooks.json,
  3. guarda el consentimiento («granted») en la base de datos de MCP2P.
Después, cierra y vuelve a abrir el panel de Antigravity. Para deshacerlo: botón «Quitar registro» o `--undo`.
"""
import argparse
import sqlite3
import sys
import time

from pathlib import Path

REPO = str(Path(__file__).resolve().parents[1])
sys.path.insert(0, REPO)
from src.adapters.terminal import mcp_injection as m  # noqa: E402

NAMESPACE, KEY = "terminal_matrix", "agy_global_mcp_consent"


def set_consent(value: str) -> None:
    con = sqlite3.connect(__import__("os").environ.get("MCP2P_DB_PATH") or f"{REPO}/mcp2p_local.db", timeout=10)
    try:
        cur = con.execute("UPDATE extension_settings SET value=?, updated_at=? WHERE namespace=? AND key=?",
                          (value, time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()), NAMESPACE, KEY))
        if cur.rowcount == 0:
            con.execute("INSERT INTO extension_settings(namespace,key,value,updated_at) VALUES (?,?,?,?)",
                        (NAMESPACE, KEY, value, time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())))
        con.commit()
    finally:
        con.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="ejecutar de verdad")
    ap.add_argument("--undo", action="store_true", help="quitar el registro y marcar el consentimiento como rechazado")
    args = ap.parse_args()
    st = m.agy_registration_state()
    print("Estado actual del registro en Antigravity:", st)
    if args.undo:
        if not args.apply:
            print("(simulación) quitaría la entrada y los hooks de MCP2P; use --undo --apply")
            return 0
        print("mcp:", m.unregister_agy_mcp())
        print("hooks:", m.unregister_agy_hooks())
        set_consent("declined")
        return 0
    replace = st.get("state") == "manual" and not st.get("hub_proxy_only")
    print("Entrada que se escribirá (sin token):", m.build_agy_entry())
    print("¿Reemplaza una entrada manual antigua (queda copia .mcp2p.bak)?:", replace)
    if not args.apply:
        print("\n(simulación) no se ha escrito nada. Para aplicar: register_agy_mcp.py --apply")
        return 0
    r1 = m.ensure_agy_mcp_registered(replace_unmanaged=replace)
    print("mcp:", r1)
    if not r1.get("registered"):
        print("No se pudo registrar; no se toca el consentimiento.")
        return 1
    print("hooks:", m.ensure_agy_hooks_registered())
    set_consent("granted")
    print("Consentimiento guardado como 'granted'. Cierra y vuelve a abrir el panel de Antigravity.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
