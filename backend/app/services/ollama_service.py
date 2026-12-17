import httpx
from pydantic import BaseModel, Field


OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_MODEL = "llama3.2:1b"


class PlanStep(BaseModel):
    id: str
    agent: str
    action: str
    tool: str = "ai_reason"
    status: str = "pending"


class MissionPlan(BaseModel):
    mission: str
    steps: list[PlanStep] = Field(min_length=1, max_length=8)


class OllamaService:
    async def health(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(f"{OLLAMA_URL}/api/tags")
                response.raise_for_status()
                models = response.json().get("models", [])

            available = any(
                model.get("name") == OLLAMA_MODEL
                or model.get("name", "").startswith("gemma3:270m")
                for model in models
            )

            return {
                "provider": "Ollama",
                "model": OLLAMA_MODEL,
                "connected": True,
                "model_available": available,
            }
        except httpx.HTTPError:
            return {
                "provider": "Ollama",
                "model": OLLAMA_MODEL,
                "connected": False,
                "model_available": False,
            }

    async def _chat(
        self,
        messages: list[dict],
        num_predict: int,
        temperature: float = 0.1,
        json_mode: bool = True,
    ) -> str:
        payload = {
            "model": OLLAMA_MODEL,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": num_predict,
            },
        }
        if json_mode:
            payload["format"] = "json"

        try:
            async with httpx.AsyncClient(timeout=90.0) as client:
                response = await client.post(
                    f"{OLLAMA_URL}/api/chat",
                    json=payload,
                )
                response.raise_for_status()
                data = response.json()
        except httpx.ConnectError as exc:
            raise RuntimeError("Ollama is not running.") from exc
        except httpx.TimeoutException as exc:
            raise RuntimeError("Ollama response timed out.") from exc
        except httpx.HTTPError as exc:
            raise RuntimeError("Ollama API request failed.") from exc

        return data.get("message", {}).get("content", "")

    async def create_plan(
        self,
        task: str,
        requirements: list[str] | None = None,
    ) -> MissionPlan:
        requirement_block = ""
        if requirements:
            lines = "\n".join(f"- {item}" for item in requirements)
            requirement_block = f"\nOperator requirements to cover:\n{lines}\n"

        prompt = f"""
You are a simple task planning assistant for MEMORY RELAY AI.

Task: {task}
{requirement_block}
Return a JSON object only with this structure:
{{
  "mission": "brief mission description",
  "steps": [
    {{
      "id": "step_1",
      "agent": "Planner",
      "action": "specific practical action",
      "tool": "ai_reason",
      "status": "pending"
    }}
  ]
}}

Provide 3 to 5 practical backend steps.
Do not include UI design.
Do not claim a step has been executed.
Keep every "action" short: one line, under 200 characters.

Allowed "tool" values and nothing else:
- "ai_reason": analysis, drafting, summarising or reasoning text only.
- "memory_search": search persistent memory with Geniffy.
- "memory_remember": write a memory with Geniffy.
- "memory_round_trip": save a uniquely identifiable memory and read it back
  to prove persistence. Use it whenever the task mentions memory, recall,
  persistence, checkpoint, verification or proof.
- "unsupported": the action needs files, git, servers, browsers, mail,
  installs, deployments or any other system this backend cannot reach.

Never use "ai_reason" for an action with external side effects.
Use "unsupported" for those actions instead.

Prefer real memory tools over "ai_reason" whenever the step is about
remembering, recalling or verifying stored information. At least one step
must use a memory tool when the task mentions memory or persistence.
"""

        content = await self._chat(
            [{"role": "user", "content": prompt}],
            num_predict=400,
        )

        try:
            return MissionPlan.model_validate_json(content)
        except Exception as exc:
            raise RuntimeError(
                "Ollama returned an invalid mission plan."
            ) from exc

    async def complete(
        self,
        action: str,
        context: str | None = None,
        num_predict: int = 512,
    ) -> str:
        system = (
            "You are the text reasoning agent inside MEMORY RELAY AI. "
            "Return a concise, useful text result for the requested action. "
            "Never claim to have performed external actions."
        )

        user = f"Mission context: {context}\n\nAction: {action}" if context else action

        attempts = [
            (user, num_predict),
            (
                "Provide a short, direct text result for this action: "
                + action[:1200],
                256,
            ),
        ]

        last_error = "Ollama returned an empty result."
        for prompt, token_limit in attempts:
            try:
                content = await self._chat(
                    [
                        {"role": "system", "content": system},
                        {"role": "user", "content": prompt},
                    ],
                    num_predict=token_limit,
                    temperature=0.0,
                    json_mode=False,
                )
                result = content.strip()
                if result:
                    return result
                last_error = "Ollama returned an empty result after retry."
            except RuntimeError as exc:
                last_error = str(exc)

        raise RuntimeError(last_error)
