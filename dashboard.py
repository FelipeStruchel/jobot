from __future__ import annotations

import json
from datetime import datetime

import streamlit as st

from ai.job_evaluator import refine_prompt_with_feedback
from config import settings
from database import db

st.set_page_config(page_title="Catho Job Monitor", page_icon="💼", layout="wide")


def _interest_label(score: int | None) -> str:
    if score is None:
        return "Pendente"
    if score >= 80:
        return "🟢 Alto"
    if score >= 65:
        return "🔵 Médio"
    if score >= 50:
        return "🟠 Baixo"
    return "🔴 Sem Interesse"


_FILTER_LABELS = {
    "escala_6x1": "⛔ 6x1",
    "contrato_temporario": "⛔ Temporário",
    "distancia": "⛔ Distância",
}


def main() -> None:
    st.title("💼 Catho Job Monitor")

    db.init_db()
    rows = db.get_all_jobs()

    if not rows:
        st.info("Nenhuma vaga no banco de dados ainda. Rode o pipeline primeiro.")
        return

    # ── Sidebar: Filters ──────────────────────────────────────
    st.sidebar.header("Filtros")

    interest_options = ["Todos", "🟢 Alto", "🔵 Médio", "🟠 Baixo", "🔴 Sem Interesse", "Pendente"]
    selected_interest = st.sidebar.selectbox("Faixa de Interesse", interest_options)

    applied_filter = st.sidebar.selectbox(
        "Status Candidatura", ["Todos", "Já candidatou", "Não candidatou"]
    )

    boa_vaga_filter = st.sidebar.selectbox("Boa Vaga", ["Todos", "Sim", "Não"])

    search_text = st.sidebar.text_input("Buscar por título/empresa")

    sort_by = st.sidebar.selectbox(
        "Ordenar por", ["Data (recente)", "Score (maior)", "Score (menor)"]
    )

    # Pre-filter toggles (previously automatic, now optional)
    st.sidebar.markdown("---")
    st.sidebar.subheader("Pré-filtros")
    hide_6x1 = st.sidebar.checkbox("Ocultar escala 6x1", value=False)
    hide_temporario = st.sidebar.checkbox("Ocultar contratos temporários", value=False)
    hide_distancia = st.sidebar.checkbox("Ocultar eliminados por distância", value=False)
    show_analyzed_only = st.sidebar.checkbox("Apenas analisadas pela IA", value=False)

    # ── Sidebar: Feedback Stats ──────────────────────────────
    st.sidebar.markdown("---")
    st.sidebar.subheader("Feedback")
    stats = db.get_feedback_stats()
    if stats["total"] > 0:
        pct = round(stats["corretas"] / stats["total"] * 100)
        st.sidebar.metric("Total com feedback", stats["total"])
        st.sidebar.metric("Acertos", f"{stats['corretas']} ({pct}%)")
        st.sidebar.metric("Erros", f"{stats['incorretas']} ({100 - pct}%)")
    else:
        st.sidebar.caption("Nenhum feedback registrado ainda.")

    # ── Sidebar: Current Prompt Viewer ────────────────────────
    st.sidebar.markdown("---")
    st.sidebar.subheader("📝 Prompt Atual")
    prompt_path = settings.PROMPTS_DIR / "assistant_instructions.txt"
    if prompt_path.exists():
        mod_time = datetime.fromtimestamp(prompt_path.stat().st_mtime)
        st.sidebar.caption(f"Última modificação: {mod_time.strftime('%d/%m/%Y %H:%M:%S')}")
        with st.sidebar.expander("Ver prompt completo", expanded=False):
            st.code(prompt_path.read_text(encoding="utf-8"), language=None)
    else:
        st.sidebar.warning("Arquivo de prompt não encontrado.")

    # ── Apply filters ─────────────────────────────────────────
    filtered = []
    for row in rows:
        score = row["score_ia"]
        label = _interest_label(score)
        motivo_filtro = row["motivo_filtro"]

        # Interest filter
        if selected_interest != "Todos" and label != selected_interest:
            continue

        # Applied filter
        applied = row["can_apply_status"] == 0
        if applied_filter == "Já candidatou" and not applied:
            continue
        if applied_filter == "Não candidatou" and applied:
            continue

        # Boa vaga filter
        boa = row["boa_vaga"]
        if boa_vaga_filter == "Sim" and boa != 1:
            continue
        if boa_vaga_filter == "Não" and boa == 1:
            continue

        # Search text
        if search_text:
            text_lower = search_text.lower()
            titulo = (row["titulo"] or "").lower()
            empresa = (row["empresa"] or "").lower()
            if text_lower not in titulo and text_lower not in empresa:
                continue

        # Pre-filter toggles
        if hide_6x1 and motivo_filtro == "escala_6x1":
            continue
        if hide_temporario and motivo_filtro == "contrato_temporario":
            continue
        if hide_distancia and motivo_filtro == "distancia":
            continue
        if show_analyzed_only and row["analisada"] != 1:
            continue

        filtered.append(row)

    # Sort
    if sort_by == "Score (maior)":
        filtered.sort(key=lambda r: r["score_ia"] or 0, reverse=True)
    elif sort_by == "Score (menor)":
        filtered.sort(key=lambda r: r["score_ia"] or 0)

    # ── Stats ─────────────────────────────────────────────────
    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Total", len(rows))
    col2.metric("Filtradas", len(filtered))
    col3.metric("Boas Vagas", sum(1 for r in rows if r["boa_vaga"] == 1))
    col4.metric("Já Candidatou", sum(1 for r in rows if r["can_apply_status"] == 0))
    col5.metric(
        "Pré-filtradas",
        sum(1 for r in rows if r["motivo_filtro"] is not None),
    )

    st.divider()

    # ── Job list ──────────────────────────────────────────────
    for row in filtered:
        score = row["score_ia"]
        label = _interest_label(score)
        applied = row["can_apply_status"] == 0
        titulo = row["titulo"] or "Sem título"
        empresa = row["empresa"] or "N/A"
        motivo_filtro = row["motivo_filtro"]

        # Build header with badges
        badges = []
        if applied:
            badges.append("✅")
        if motivo_filtro:
            badges.append(_FILTER_LABELS.get(motivo_filtro, f"⛔ {motivo_filtro}"))

        header = f"{''.join(badges)} {titulo} — {empresa}"
        if score is not None:
            header += f" | Score: {score} ({label})"
        elif motivo_filtro:
            header += f" | {_FILTER_LABELS.get(motivo_filtro, motivo_filtro)}"
        else:
            header += " | Pendente"

        with st.expander(header, expanded=False):
            c1, c2, c3, c4 = st.columns(4)
            c1.write(f"**Local:** {row['cidade']}/{row['uf']}")
            c2.write(f"**Regime:** {row['regime_contrato'] or 'N/A'}")
            c3.write(f"**Salário:** {row['salario_info'] or 'N/A'}")

            transit_min = row["transit_minutes"] if "transit_minutes" in row.keys() else None
            if transit_min is not None:
                c4.write(f"**Deslocamento:** {transit_min} min")
            else:
                c4.write(f"**Status:** {'✅ Já candidatou' if applied else '⏳ Não candidatou'}")

            if row["link"]:
                st.link_button("🔗 Abrir no Catho", row["link"])

            # AI evaluation
            if row["avaliacao_ia"]:
                st.markdown(f"**Avaliação IA:** {row['avaliacao_ia']}")

            # ── Feedback section ──────────────────────────────
            if row["analisada"] == 1:
                st.markdown("---")
                job_id = row["job_id"]
                existing_fb = db.get_feedback(job_id)

                if existing_fb:
                    correct_text = "✅ Acertou" if existing_fb["correct"] else "❌ Errou"
                    comment = existing_fb.get("comment") or ""
                    st.markdown(f"**Feedback:** {correct_text}")
                    if comment:
                        st.markdown(f"**Motivo:** {comment}")

                    # Allow editing
                    with st.popover("Editar feedback"):
                        new_correct = st.radio(
                            "A IA acertou?",
                            ["Acertou", "Errou"],
                            index=0 if existing_fb["correct"] else 1,
                            key=f"edit_fb_{job_id}",
                        )
                        new_comment = st.text_input(
                            "Motivo (opcional)",
                            value=comment,
                            key=f"edit_comment_{job_id}",
                        )
                        if st.button("Salvar", key=f"edit_save_{job_id}"):
                            is_correct = new_correct == "Acertou"
                            db.save_feedback(job_id, is_correct, new_comment or None)
                            if not is_correct:
                                refine_prompt_with_feedback()
                            st.success("Feedback atualizado!")
                            st.rerun()
                else:
                    fb_cols = st.columns([1, 1, 3])
                    with fb_cols[0]:
                        if st.button("👍 Acertou", key=f"fb_ok_{job_id}"):
                            db.save_feedback(job_id, correct=True)
                            st.rerun()
                    with fb_cols[1]:
                        if st.button("👎 Errou", key=f"fb_nok_{job_id}"):
                            st.session_state[f"show_comment_{job_id}"] = True

                    # Show comment input when "Errou" is clicked
                    if st.session_state.get(f"show_comment_{job_id}"):
                        comment = st.text_input(
                            "O que deveria ser diferente?",
                            key=f"comment_{job_id}",
                        )
                        if st.button("Salvar feedback negativo", key=f"save_neg_{job_id}"):
                            db.save_feedback(job_id, correct=False, comment=comment or None)
                            refine_prompt_with_feedback()
                            st.session_state.pop(f"show_comment_{job_id}", None)
                            st.rerun()

            # Description
            if row["descricao"]:
                st.markdown("---")
                st.markdown("**Descrição da Vaga:**")
                st.text(row["descricao"][:3000])

            # Questions and answers
            perguntas_raw = row["perguntas"]
            respostas_raw = row["respostas"]
            if perguntas_raw and respostas_raw:
                st.markdown("---")
                st.markdown("**Perguntas e Respostas:**")
                try:
                    perguntas = (
                        json.loads(perguntas_raw)
                        if isinstance(perguntas_raw, str)
                        else perguntas_raw
                    )
                    respostas = (
                        json.loads(respostas_raw)
                        if isinstance(respostas_raw, str)
                        else respostas_raw
                    )
                    respostas_list = (
                        respostas.get("respostas", []) if isinstance(respostas, dict) else []
                    )
                    for i, r in enumerate(respostas_list, 1):
                        st.markdown(f"**Pergunta {i}:** {r.get('pergunta', '?')}")
                        st.markdown(f"**Resposta:** {r.get('resposta') or '-'}")
                        st.markdown("")
                except (json.JSONDecodeError, AttributeError):
                    st.text("Erro ao carregar perguntas/respostas")


if __name__ == "__main__":
    main()
