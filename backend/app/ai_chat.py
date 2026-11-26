import json
import os
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from threading import Lock
from typing import Any, Callable

from sqlalchemy.orm import Session

from . import crud


@dataclass
class ChatSessionState:
    created_at: float
    last_access: float
    messages: list[dict[str, str]] = field(default_factory=list)


class AIChatService:
    def __init__(self):
        self._sessions: dict[str, ChatSessionState] = {}
        self._lock = Lock()

    @property
    def enabled(self) -> bool:
        return os.getenv("AI_CHAT_ENABLED", "true").lower() == "true"

    @property
    def api_key(self) -> str:
        return os.getenv("OPENAI_API_KEY", "").strip()

    @property
    def model(self) -> str:
        return os.getenv("OPENAI_MODEL", "gpt-4.1-mini")

    @property
    def timeout_seconds(self) -> int:
        return int(os.getenv("AI_CHAT_TIMEOUT_SECONDS", "90"))

    @property
    def max_turns(self) -> int:
        return max(5, int(os.getenv("AI_CHAT_MAX_TURNS", "20")))

    @property
    def session_ttl_minutes(self) -> int:
        return max(5, int(os.getenv("AI_CHAT_SESSION_TTL_MINUTES", "120")))

    def _cleanup_expired_sessions(self) -> None:
        ttl_seconds = self.session_ttl_minutes * 60
        now = time.time()
        expired_ids = [sid for sid, state in self._sessions.items() if (now - state.last_access) > ttl_seconds]
        for sid in expired_ids:
            self._sessions.pop(sid, None)

    def _create_session_unlocked(self) -> str:
        session_id = str(uuid.uuid4())
        now = time.time()
        self._sessions[session_id] = ChatSessionState(created_at=now, last_access=now)
        return session_id

    def create_session(self) -> str:
        with self._lock:
            self._cleanup_expired_sessions()
            return self._create_session_unlocked()

    def _get_or_create_session(self, session_id: str | None) -> tuple[str, ChatSessionState]:
        with self._lock:
            self._cleanup_expired_sessions()
            if not session_id or session_id not in self._sessions:
                session_id = self._create_session_unlocked()
            session = self._sessions[session_id]
            session.last_access = time.time()
            return session_id, session

    def _append_session_message(self, session_id: str, role: str, content: str) -> None:
        with self._lock:
            if session_id not in self._sessions:
                return
            state = self._sessions[session_id]
            state.messages.append({"role": role, "content": content})
            max_messages = self.max_turns * 2
            if len(state.messages) > max_messages:
                state.messages = state.messages[-max_messages:]
            state.last_access = time.time()

    def _request_openai(self, path: str, *, timeout: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.api_key:
            raise RuntimeError("Configura OPENAI_API_KEY sul backend.")
        request = urllib.request.Request(
            url=f"https://api.openai.com/v1/{path}",
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)

    def _call_openai(self, messages: list[dict[str, str]], *, force_json: bool = False) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "store": False,
            "max_completion_tokens": 800,
        }
        if force_json:
            payload["response_format"] = {"type": "json_object"}

        try:
            response = self._request_openai("chat/completions", timeout=self.timeout_seconds, payload=payload)
            content = response["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("Empty message")
            return content
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"OpenAI ha restituito un errore HTTP ({exc.code}).") from exc
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("Risposta OpenAI non disponibile.") from exc

    @staticmethod
    def _extract_json_object(text: str) -> dict[str, Any] | None:
        text = text.strip()
        if not text:
            return None

        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None

        maybe = text[start : end + 1]
        try:
            parsed = json.loads(maybe)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return None

        return None

    def health(self) -> dict[str, Any]:
        status = {
            "enabled": self.enabled,
            "reachable": False,
            "model": self.model,
            "model_available": False,
            "detail": None,
        }
        if not self.enabled:
            return dict(status, detail="Chat AI disabilitata.")
        if not self.api_key:
            return dict(status, detail="Configura OPENAI_API_KEY sul backend.")

        try:
            self._request_openai(f"models/{urllib.parse.quote(self.model, safe='')}", timeout=8)
            return dict(status, reachable=True, model_available=True)
        except urllib.error.HTTPError as exc:
            return dict(status, reachable=True, detail=f"OpenAI ha restituito un errore HTTP ({exc.code}).")
        except (OSError, ValueError):
            return dict(status, detail="OpenAI non raggiungibile.")

    def _build_tool_functions(self, db: Session) -> dict[str, Callable[..., dict[str, Any]]]:
        def monthly_summary(year: int, month: int) -> dict[str, Any]:
            summary = crud.get_monthly_summary(db, year=year, month=month)
            payload = summary.model_dump()
            # In Home, paid amounts are used for internal monthly equalization only.
            contributions = payload.get("person_contributions", {})
            marco_paid = float(contributions.get("MARCO", {}).get("paid", 0.0))
            anna_paid = float(contributions.get("ANNA", {}).get("paid", 0.0))
            delta = round(marco_paid - anna_paid, 2)
            payload["person_contributions"] = {
                "MARCO": {"paid": marco_paid},
                "ANNA": {"paid": anna_paid},
            }
            if delta > 0:
                payload["equalization_hint"] = {
                    "delta_marco_minus_anna": delta,
                    "message": (
                        f"Marco ha anticipato {delta:.2f} EUR rispetto ad Anna nel mese. "
                        f"Nel mese successivo Marco puo' pagare circa {delta:.2f} EUR in meno per riequilibrare."
                    ),
                }
            elif delta < 0:
                payload["equalization_hint"] = {
                    "delta_marco_minus_anna": delta,
                    "message": (
                        f"Anna ha anticipato {abs(delta):.2f} EUR rispetto a Marco nel mese. "
                        f"Nel mese successivo Anna puo' pagare circa {abs(delta):.2f} EUR in meno per riequilibrare."
                    ),
                }
            else:
                payload["equalization_hint"] = {
                    "delta_marco_minus_anna": 0.0,
                    "message": "Nel mese i pagamenti Marco/Anna risultano gia' bilanciati.",
                }
            return payload

        def yearly_summary(year: int) -> dict[str, Any]:
            summary = crud.get_yearly_summary(db, year=year)
            return summary.model_dump()

        def category_breakdown(year: int, month: int) -> dict[str, Any]:
            summary = crud.get_monthly_summary(db, year=year, month=month).model_dump()
            category_pairs = sorted(
                summary.get("expenses_by_category", {}).items(),
                key=lambda item: item[1],
                reverse=True,
            )
            return {
                "year": year,
                "month": month,
                "total_expenses": summary.get("total_expenses", 0),
                "expenses_by_category": [{"category": k, "amount": v} for k, v in category_pairs],
            }

        def month_compare(year_a: int, month_a: int, year_b: int, month_b: int) -> dict[str, Any]:
            a = crud.get_monthly_summary(db, year=year_a, month=month_a).model_dump()
            b = crud.get_monthly_summary(db, year=year_b, month=month_b).model_dump()
            return {
                "month_a": {
                    "year": year_a,
                    "month": month_a,
                    "total_income": a["total_income"],
                    "total_expenses": a["total_expenses"],
                    "balance": a["balance"],
                },
                "month_b": {
                    "year": year_b,
                    "month": month_b,
                    "total_income": b["total_income"],
                    "total_expenses": b["total_expenses"],
                    "balance": b["balance"],
                },
                "differences": {
                    "income": b["total_income"] - a["total_income"],
                    "expenses": b["total_expenses"] - a["total_expenses"],
                    "balance": b["balance"] - a["balance"],
                },
            }

        def large_advances_balance() -> dict[str, Any]:
            return crud.get_large_advances_balance(db)

        def major_expenses_by_year(year: int) -> dict[str, Any]:
            expenses = crud.get_major_expenses_by_year(db, year=year, skip=0, limit=1000)
            total = sum(float(item.amount) for item in expenses)
            by_category: dict[str, float] = {}
            for item in expenses:
                by_category[item.category] = by_category.get(item.category, 0.0) + float(item.amount)
            categories_sorted = sorted(by_category.items(), key=lambda kv: kv[1], reverse=True)
            return {
                "year": year,
                "count": len(expenses),
                "total": total,
                "by_category": [{"category": k, "amount": v} for k, v in categories_sorted],
            }

        return {
            "monthly_summary": monthly_summary,
            "yearly_summary": yearly_summary,
            "category_breakdown": category_breakdown,
            "month_compare": month_compare,
            "large_advances_balance": large_advances_balance,
            "major_expenses_by_year": major_expenses_by_year,
        }

    def _coerce_int(self, value: Any) -> int:
        if isinstance(value, bool):
            raise ValueError("Invalid integer value")
        return int(value)

    def _execute_tool(self, db: Session, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        tools = self._build_tool_functions(db)
        if tool_name not in tools:
            raise ValueError(f"Unsupported tool: {tool_name}")

        fn = tools[tool_name]
        if tool_name in {
            "monthly_summary",
            "yearly_summary",
            "category_breakdown",
            "major_expenses_by_year",
            "month_compare",
        }:
            for key in [k for k in arguments.keys() if k.startswith("year")]:
                arguments[key] = self._coerce_int(arguments[key])
            for key in [k for k in arguments.keys() if k.startswith("month")]:
                arguments[key] = self._coerce_int(arguments[key])

        return fn(**arguments)

    def _build_planner_prompt(self) -> str:
        return (
            "Sei un orchestratore tool per un assistente finanziario familiare. "
            "Decidi se serve usare un tool per rispondere alla richiesta utente.\n"
            "Tool disponibili:\n"
            "- monthly_summary(year, month)\n"
            "- yearly_summary(year)\n"
            "- category_breakdown(year, month)\n"
            "- month_compare(year_a, month_a, year_b, month_b)\n"
            "- large_advances_balance()\n"
            "- major_expenses_by_year(year)\n"
            "Rispondi SOLO con JSON valido, senza markdown, formato:\n"
            "{\"action\":\"tool_call\",\"tool_name\":\"...\",\"arguments\":{...}}\n"
            "oppure\n"
            "{\"action\":\"answer\",\"answer\":\"...\"}\n"
            "Regole: se l'utente chiede dati numerici, trend, confronti o categorie, usa sempre tool_call."
        )

    def _build_answer_prompt(self, now_iso: str, tool_results: list[dict[str, Any]]) -> str:
        tool_payload = json.dumps(tool_results, ensure_ascii=False)
        return (
            "Sei un assistente esperto di contabilità familiare. "
            f"Data attuale: {now_iso}. "
            "Rispondi in italiano, in modo pratico e chiaro. "
            "Dai consigli concreti e motivati, ma evita toni assoluti. "
            "Regole dominio Gestionale Famiglia: "
            "nelle Spese Mensili i campi person_contributions indicano chi ha pagato nel mese per il riequilibrio interno, "
            "NON debiti reali verso il sistema; evita frasi come 'X deve contribuire'. "
            "Se MARCO ha pagato piu' di ANNA nel mese, suggerisci che MARCO puo' pagare di meno nel mese successivo "
            "(o ANNA di piu') per compensare la differenza. "
            "Usa SOLO i dati tool forniti quando citi numeri.\n"
            f"TOOL_RESULTS={tool_payload}"
        )

    def _build_chart_specs(self, used_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not used_tools:
            return []

        last = used_tools[-1]
        name = last.get("tool_name")
        result = last.get("result", {})

        if name == "yearly_summary":
            months = result.get("months", [])
            return [
                {
                    "type": "line",
                    "title": f"Andamento Bilancio {result.get('year', '')}",
                    "data": [
                        {"label": item.get("label", ""), "value": float(item.get("balance", 0.0))}
                        for item in months
                    ],
                }
            ]

        if name in {"category_breakdown", "major_expenses_by_year"}:
            points = result.get("expenses_by_category") or result.get("by_category") or []
            return [
                {
                    "type": "pie",
                    "title": "Distribuzione per categoria",
                    "data": [
                        {"label": item.get("category", "N/A"), "value": float(item.get("amount", 0.0))}
                        for item in points[:10]
                    ],
                }
            ]

        if name == "month_compare":
            month_a = result.get("month_a", {})
            month_b = result.get("month_b", {})
            label_a = f"{self._coerce_int(month_a.get('month', 0)):02d}/{month_a.get('year', '')}"
            label_b = f"{self._coerce_int(month_b.get('month', 0)):02d}/{month_b.get('year', '')}"
            return [
                {
                    "type": "bar",
                    "title": "Confronto Spese Mensili",
                    "data": [
                        {"label": label_a, "value": float(month_a.get("total_expenses", 0.0))},
                        {"label": label_b, "value": float(month_b.get("total_expenses", 0.0))},
                    ],
                }
            ]

        if name == "monthly_summary":
            by_category = result.get("expenses_by_category", {})
            sorted_points = sorted(by_category.items(), key=lambda kv: kv[1], reverse=True)
            return [
                {
                    "type": "pie",
                    "title": f"Spese per Categoria {int(result.get('month', 0)):02d}/{result.get('year', '')}",
                    "data": [{"label": k, "value": float(v)} for k, v in sorted_points[:10]],
                }
            ]

        if name == "large_advances_balance":
            return [
                {
                    "type": "bar",
                    "title": "Contributi Grossi Anticipi",
                    "data": [
                        {"label": "Marco", "value": float(result.get("marco_total", 0.0))},
                        {"label": "Anna", "value": float(result.get("anna_total", 0.0))},
                    ],
                }
            ]

        return []

    def _build_suggested_actions(self, used_tools: list[dict[str, Any]], user_message: str) -> list[dict[str, Any]]:
        if not used_tools:
            return [
                {"label": "Vuoi che analizziamo il mese corrente per categoria e bilancio?"},
                {"label": "Preferisci un confronto tra questo mese e il precedente?"},
                {"label": "Ti preparo una vista annuale con i mesi migliori e peggiori?"},
            ]

        last = used_tools[-1]
        tool_name = last.get("tool_name")
        args = last.get("arguments", {})

        if tool_name == "monthly_summary":
            year = args.get("year")
            month = args.get("month")
            if isinstance(year, int) and isinstance(month, int):
                prev_month = 12 if month == 1 else month - 1
                prev_year = year - 1 if month == 1 else year
                return [
                    {
                        "label": f"Vuoi confrontare {month:02d}/{year} con {prev_month:02d}/{prev_year}?",
                        "tool_call": {
                            "tool_name": "month_compare",
                            "arguments": {
                                "year_a": prev_year,
                                "month_a": prev_month,
                                "year_b": year,
                                "month_b": month,
                            },
                        },
                    },
                    {
                        "label": f"Vuoi vedere le categorie che pesano di più in {month:02d}/{year}?",
                        "tool_call": {
                            "tool_name": "category_breakdown",
                            "arguments": {"year": year, "month": month},
                        },
                    },
                    {
                        "label": f"Vuoi anche il trend annuale del bilancio {year}?",
                        "tool_call": {
                            "tool_name": "yearly_summary",
                            "arguments": {"year": year},
                        },
                    },
                ]

        if tool_name == "month_compare":
            year_b = args.get("year_b")
            month_b = args.get("month_b")
            actions = [
                {"label": "Vuoi che analizziamo quali categorie spiegano la differenza tra i due mesi?"},
                {"label": "Vuoi estendere il confronto agli ultimi 6 mesi?"},
                {"label": "Preferisci un piano pratico di riduzione spese per il prossimo mese?"},
            ]
            if isinstance(year_b, int) and isinstance(month_b, int):
                actions[0]["tool_call"] = {
                    "tool_name": "category_breakdown",
                    "arguments": {"year": year_b, "month": month_b},
                }
                actions[1]["tool_call"] = {
                    "tool_name": "yearly_summary",
                    "arguments": {"year": year_b},
                }
            return actions

        if tool_name == "category_breakdown":
            year = args.get("year")
            month = args.get("month")
            actions = [
                {"label": "Vuoi confrontare queste categorie con il mese precedente?"},
                {"label": "Vuoi una soglia obiettivo per ciascuna categoria il mese prossimo?"},
                {"label": "Vuoi vedere anche l'impatto sul bilancio totale del mese?"},
            ]
            if isinstance(year, int) and isinstance(month, int):
                prev_month = 12 if month == 1 else month - 1
                prev_year = year - 1 if month == 1 else year
                actions[0]["tool_call"] = {
                    "tool_name": "month_compare",
                    "arguments": {
                        "year_a": prev_year,
                        "month_a": prev_month,
                        "year_b": year,
                        "month_b": month,
                    },
                }
                actions[2]["tool_call"] = {
                    "tool_name": "monthly_summary",
                    "arguments": {"year": year, "month": month},
                }
            return actions

        if tool_name == "yearly_summary":
            year = args.get("year")
            if isinstance(year, int):
                return [
                    {"label": f"Vuoi identificare i 3 mesi peggiori del {year} e come migliorarli?"},
                    {"label": f"Vuoi isolare l'andamento bollette nel {year}?"},
                    {
                        "label": "Vuoi un confronto con l'anno precedente?",
                        "tool_call": {
                            "tool_name": "yearly_summary",
                            "arguments": {"year": year - 1},
                        },
                    },
                ]

        if tool_name == "large_advances_balance":
            return [
                {"label": "Vuoi una simulazione di riequilibrio tra Marco e Anna?"},
                {"label": "Vuoi vedere come cambierebbe il saldo con un versamento extra?"},
                {"label": "Vuoi un riepilogo mensile degli anticipi più rilevanti?"},
            ]

        if tool_name == "major_expenses_by_year":
            return [
                {"label": "Vuoi confrontare le grosse spese con l'anno precedente?"},
                {"label": "Vuoi individuare le categorie straordinarie più ricorrenti?"},
                {"label": "Vuoi una proposta di budget annuale per le grosse spese?"},
            ]

        user_message_lower = user_message.lower()
        if "marzo" in user_message_lower:
            return [
                {"label": "Vuoi confrontare marzo con febbraio?"},
                {"label": "Vuoi confrontare marzo con la media degli ultimi mesi?"},
                {"label": "Vuoi vedere il dettaglio categorie di marzo?"},
            ]

        return [
            {"label": "Vuoi un confronto col mese precedente?"},
            {"label": "Vuoi il dettaglio per categoria?"},
            {"label": "Vuoi un suggerimento operativo per il prossimo mese?"},
        ]

    def process_message(
        self,
        db: Session,
        session_id: str | None,
        user_message: str,
        forced_tool_call: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise RuntimeError("AI chat is disabled")

        resolved_session_id, session = self._get_or_create_session(session_id)

        user_message = (user_message or "").strip()
        if not user_message:
            raise ValueError("message cannot be empty")

        history = list(session.messages)

        used_tools: list[dict[str, Any]] = []
        direct_answer: str | None = None

        if forced_tool_call:
            tool_name = str(forced_tool_call.get("tool_name", "")).strip()
            arguments = forced_tool_call.get("arguments", {}) or {}
            if not isinstance(arguments, dict):
                arguments = {}
            try:
                tool_result = self._execute_tool(db, tool_name, arguments)
            except Exception as exc:
                tool_result = {"error": str(exc)}
            used_tools.append(
                {
                    "tool_name": tool_name,
                    "arguments": arguments,
                    "result": tool_result,
                }
            )

        else:
            planner_messages: list[dict[str, str]] = [{"role": "system", "content": self._build_planner_prompt()}]
            planner_messages.extend(history)
            planner_messages.append({"role": "user", "content": user_message})

            for _ in range(2):
                planner_raw = self._call_openai(planner_messages, force_json=True)
                planner_json = self._extract_json_object(planner_raw) or {}
                action = planner_json.get("action")

                if action == "answer":
                    direct_answer = str(planner_json.get("answer", "")).strip()
                    break

                if action != "tool_call":
                    break

                tool_name = str(planner_json.get("tool_name", "")).strip()
                arguments = planner_json.get("arguments", {})
                if not isinstance(arguments, dict):
                    arguments = {}

                try:
                    tool_result = self._execute_tool(db, tool_name, arguments)
                except Exception as exc:
                    tool_result = {"error": str(exc)}

                used_tools.append(
                    {
                        "tool_name": tool_name,
                        "arguments": arguments,
                        "result": tool_result,
                    }
                )

                planner_messages.append({"role": "assistant", "content": json.dumps(planner_json, ensure_ascii=False)})
                planner_messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Risultato tool eseguito (JSON): "
                            + json.dumps({"tool_name": tool_name, "result": tool_result}, ensure_ascii=False)
                            + "\nSe hai abbastanza dati, ora rispondi con action=answer."
                        ),
                    }
                )

        if direct_answer:
            assistant_text = direct_answer
        else:
            now_iso = datetime.utcnow().strftime("%Y-%m-%d")
            answer_messages: list[dict[str, str]] = [
                {"role": "system", "content": self._build_answer_prompt(now_iso, used_tools)},
            ]
            # Keep forced follow-ups fast and robust by avoiding full-history prompt growth.
            if forced_tool_call:
                answer_messages.extend(history[-2:])
            else:
                answer_messages.extend(history[-8:])
            answer_messages.append({"role": "user", "content": user_message})
            assistant_text = self._call_openai(answer_messages, force_json=False).strip()

        self._append_session_message(resolved_session_id, "user", user_message)
        self._append_session_message(resolved_session_id, "assistant", assistant_text)

        suggested_actions = self._build_suggested_actions(used_tools, user_message)
        return {
            "session_id": resolved_session_id,
            "answer": assistant_text,
            "charts": self._build_chart_specs(used_tools),
            "used_tools": [{"tool_name": item["tool_name"], "arguments": item["arguments"]} for item in used_tools],
            "suggested_questions": [item.get("label", "") for item in suggested_actions if item.get("label")],
            "suggested_actions": suggested_actions,
        }


service = AIChatService()
