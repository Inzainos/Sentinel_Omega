"""Pestaña Agente — render para dashboard Streamlit.

Dos modelos dentro de Sentinel (re-apunte 2026-12-08):
- Ligero  nemotron-mini  — preguntas, ventana 4.096, pack recortado.
- Pesado  gemma3:4b      — tareas / auditoría, ventana 131.072.

Salud vía agent_bridge.agent_health(); últimas tareas del almacén JSONL
sentinel_omega/data/modelo_tareas.jsonl. La pestaña solo usa lo que
agent_health() y el JSONL proveen: si un dato no existe se muestra como
"sin dato", nunca como 0 (regla 7 del repo: falta de dato = NULL).
"""
from __future__ import annotations
import streamlit as st
import pandas as pd

SIN_DATO = "sin dato"

# Modelos elegidos por el Capitán 2026-12-08 (plan §1). Datos estáticos de
# presentación; el estado vivo (instalado / cargado) viene de agent_health().
MODELOS_ESPERADOS = (
    {"rol": "ligero", "modelo": "nemotron-mini", "uso": "preguntas", "ventana": 4096},
    {"rol": "pesado", "modelo": "gemma3:4b", "uso": "tareas / auditoría", "ventana": 131072},
)

# Contrato agent_health() (plan §5, decisión D-VIG-1: almacén JSONL):
#   ollama_ok: bool, ollama_models: [str], ollama_error: str | None,
#   modelos: [{rol, modelo, uso, ventana, instalado: bool, cargado: bool|None}],
#   ultimas_tareas: [{id, modelo, rol, prompt, respuesta, duracion_s, created_at}],
#   task_store: str (ruta del JSONL), task_store_existe: bool


def _salud_modelo(health, esperado):
    """Normaliza la salud de un modelo esperado contra health["modelos"].

    Devuelve un dict con rol/modelo/uso/ventana (estáticos) + instalado /
    cargado (vivos, o None = sin dato si agent_health() no los reporta).
    """
    nombre = esperado["modelo"]
    vivo = None
    for m in health.get("modelos") or []:
        if isinstance(m, dict) and str(m.get("modelo", "")).startswith(nombre):
            vivo = m
            break
    out = dict(esperado)
    out["instalado"] = vivo.get("instalado") if vivo else None
    out["cargado"] = vivo.get("cargado") if vivo else None
    return out


def _fmt_instalado(valor):
    if valor is True:
        return "instalado"
    if valor is False:
        return "no instalado"
    return SIN_DATO


def _fmt_cargado(valor):
    if valor is True:
        return "cargado en VRAM"
    if valor is False:
        return "no cargado"
    return SIN_DATO


def _fmt_duracion(valor):
    """Duración en segundos; None / NaN / no numérico = sin dato, nunca 0.

    Ojo: pandas convierte el None del JSONL en NaN al armar el DataFrame
    y .map() sí lo pasa por aquí (float('nan') no es None), así que el
    NaN se trata como dato ausente, no como "nan s".
    """
    if valor is None:
        return SIN_DATO
    try:
        num = float(valor)
    except (TypeError, ValueError):
        return SIN_DATO
    if num != num:  # NaN
        return SIN_DATO
    return f"{num:.1f} s"


def _fmt_resultado(res):
    """Texto de resultado común a auditoría / tarea / pregunta.

    El contrato del bridge devuelve {ok, modelo, respuesta, duracion_s}
    (y pack_recortado en preguntas). Muestra modelo y duración cuando
    existen; si faltan, "sin dato", nunca un 0 inventado.
    """
    modelo = res.get("modelo") or SIN_DATO
    st.write(f"Modelo: {modelo} · Duración: {_fmt_duracion(res.get('duracion_s'))}")
    if res.get("pack_recortado") is not None:
        st.write(f"Pack recortado: {'sí' if res.get('pack_recortado') else 'no'}")
    respuesta = res.get("respuesta") or res.get("error") or SIN_DATO
    st.code(str(respuesta)[-6000:])


def render_agent_tab():
    st.subheader("🤖 Agente — Dos modelos Sentinel")
    st.caption("Ligero Nemotron Mini para preguntas (ventana 4k, pack recortado) · "
               "Pesado gemma3:4b para tareas y auditoría (ventana 131k)")

    try:
        from sentinel_omega.infrastructure.messaging.agent_bridge import agent_health
        health = agent_health()
    except Exception as e:
        st.error(f"No se pudo cargar agent_bridge: {e}")
        return

    if not isinstance(health, dict):
        st.error("agent_health() no devolvió un dict")
        return

    modelos = [_salud_modelo(health, esp) for esp in MODELOS_ESPERADOS]
    tareas = health.get("ultimas_tareas")
    if tareas is None:
        tareas = health.get("recent_tasks")  # alias aceptado
    if tareas is None:
        tareas = []

    # Métricas superiores
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Ollama", "OK" if health.get("ollama_ok") else "OFF")
    c2.metric("Ligero", _fmt_instalado(modelos[0]["instalado"]))
    c3.metric("Pesado", _fmt_instalado(modelos[1]["instalado"]))
    c4.metric("Tareas registradas",
              str(len(tareas)) if health.get("ultimas_tareas") is not None
              or health.get("recent_tasks") is not None else SIN_DATO)

    # Modelos
    with st.expander("Modelos y Ollama", expanded=False):
        for m in modelos:
            st.write(f"**{m['rol']}** — {m['modelo']} · {m['uso']} · "
                     f"ventana {m['ventana']} · {_fmt_instalado(m['instalado'])} · "
                     f"{_fmt_cargado(m['cargado'])}")
        if health.get("ollama_models"):
            st.write("Ollama disponibles:", ", ".join(health["ollama_models"]))
        else:
            st.write("Ollama disponibles:", SIN_DATO)
        if health.get("ollama_error"):
            st.warning(health["ollama_error"])
        if health.get("task_store"):
            st.write("Almacén de tareas:", health["task_store"])

    # Últimas tareas del almacén JSONL
    st.divider()
    st.markdown("#### 📋 Últimas tareas del agente")
    if tareas:
        df = pd.DataFrame(tareas)
        if "prompt" in df.columns:
            df["prompt"] = df["prompt"].astype(str).str.slice(0, 120) + "…"
        if "duracion_s" in df.columns:
            df["duracion_s"] = df["duracion_s"].map(_fmt_duracion)
        st.dataframe(df, use_container_width=True, hide_index=True)
        # Detalle de la última
        ids = [str(t.get("id", "")) for t in tareas if t.get("id") is not None]
        if ids:
            sel = st.selectbox("Ver respuesta completa de:", ids, index=0)
            full = next((t for t in tareas if str(t.get("id")) == sel), None)
            if full:
                st.markdown(f"**Modelo:** {full.get('modelo') or SIN_DATO} · "
                            f"**Rol:** {full.get('rol') or SIN_DATO} · "
                            f"**Duración:** {_fmt_duracion(full.get('duracion_s'))} · "
                            f"**Fecha:** {full.get('created_at') or SIN_DATO}")
                if full.get("respuesta"):
                    st.markdown("**Respuesta:**")
                    st.markdown(str(full["respuesta"])[:4000])
                else:
                    st.write("Respuesta:", SIN_DATO)
    elif health.get("ultimas_tareas") is None and health.get("recent_tasks") is None:
        st.info("Sin dato: agent_health() no reporta últimas tareas.")
    else:
        st.info("Aún no hay tareas registradas en el almacén JSONL. "
                "Ejecuta una auditoría, una tarea o una pregunta.")

    # Acciones
    st.divider()
    st.markdown("#### ⚡ Acciones")
    col_q, col_a, col_b = st.columns(3)
    with col_q:
        pregunta = st.text_input("Pregunta al ligero (Nemotron Mini)",
                                 placeholder="ej: ¿qué precursores hay activos?")
        if st.button("💬 Preguntar", use_container_width=True, disabled=not pregunta.strip()):
            with st.spinner("Preguntando al ligero…"):
                try:
                    from sentinel_omega.infrastructure.messaging.agent_bridge import agent_ask_qa
                    res = agent_ask_qa(pregunta, timeout=120)
                    if res.get("ok"):
                        st.success("Respuesta del ligero")
                    else:
                        st.error(f"Sin respuesta: {res.get('error') or SIN_DATO}")
                    _fmt_resultado(res)
                except Exception as e:
                    st.error(str(e))
    with col_a:
        focus = st.text_input("Focus para auditoría (opcional)",
                              placeholder="ej: reglas duras, migraciones, secretos")
        if st.button("🔍 Lanzar Auditoría", use_container_width=True):
            with st.spinner("Auditando con el pesado (puede tardar 2-4 min)…"):
                try:
                    from sentinel_omega.infrastructure.messaging.agent_bridge import agent_run_audit
                    res = agent_run_audit(focus=focus, timeout=600)
                    if res.get("ok"):
                        st.success("Auditoría completada")
                    else:
                        st.error(f"Fallo: {res.get('error') or SIN_DATO}")
                    _fmt_resultado(res)
                except Exception as e:
                    st.error(str(e))
    with col_b:
        prompt = st.text_area("Prompt para tarea directa (pesado)",
                              placeholder="ej: Audita este reporte y lista hallazgos con evidencia",
                              height=100)
        if st.button("▶️ Ejecutar Tarea", use_container_width=True, disabled=not prompt.strip()):
            with st.spinner("Ejecutando tarea con el pesado…"):
                try:
                    from sentinel_omega.infrastructure.messaging.agent_bridge import agent_run_task
                    res = agent_run_task(prompt, timeout=400)
                    if res.get("ok"):
                        st.success("Tarea completada")
                    else:
                        st.error(f"Fallo: {res.get('error') or SIN_DATO}")
                    _fmt_resultado(res)
                except Exception as e:
                    st.error(str(e))

    st.caption("Bridge: sentinel_omega/infrastructure/messaging/agent_bridge.py → "
               "Ollama (nemotron-mini / gemma3:4b) · "
               "almacén: sentinel_omega/data/modelo_tareas.jsonl")
