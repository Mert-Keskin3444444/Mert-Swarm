"""12-ajan paralel çalıştırma motoru."""
import asyncio
import json
import os
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar

import httpx

from backend.agents.roles import AGENTS, AgentDef, AgentRole, system_prompt_for
from backend.db.database import create_task, update_task
from backend.tools.registry import dispatch_tool_call, tools_for_role
from backend.tools.sandbox import ToolResult

# FAZ 3 — "Sıfır Şişme / Geçmişsiz Temiz Depolama" (Mert'in talebi): chat
# geçmişi RAM'de ~20-30 mesajla sınırlı tutulur (önceki değer 40'tı). Sadece
# RAM'de yaşar — hiçbir yerde diske yazılmaz; oturum bitince (pod durunca
# süreç tamamen söner) kendiliğinden kaybolur. "Yeni konuya geçilince"
# açıkça silinmesi için bkz. `AgentRunner.reset_history()` /
# `SwarmEngine.reset_agent()` / `reset_all_agents()` — ilgili API/WS ucunu
# masaüstü istemci "yeni sohbet" eylemine bağlamalı (bkz. backend/api/app.py).
MAX_HISTORY_MESSAGES = int(os.getenv("MERT_SWARM_MAX_HISTORY_MESSAGES", "24"))

# Bir görevde model art arda kaç kez tool-call üretebilir (sonsuz döngü koruması
# — ör. model aynı aracı hatalı argümanla tekrar tekrar çağırırsa).
MAX_TOOL_ITERATIONS = 8

# Kod yazan ajanların (H1-H4) izole git worktree'lerinin bulunduğu kök dizin.
# RunPod'da kalıcı volume altında, her ajan sadece kendi alt dizinine kilitlenir.
WORKTREES_BASE = os.getenv("MERT_SWARM_WORKTREES_BASE", "/workspace/worktrees")

# `delegate_to_agent` (swarm_tools) ile `SwarmEngine.dispatch()` içine girilen
# aktif delegasyon zinciri. AgentRunner.run_task kendi içindeki tool-calling
# döngüsünde her şeyi `self._lock` (reentrant OLMAYAN bir asyncio.Lock) ile
# sarıyor; A ajanı B'ye devredip B de (hâlâ A'nın kilidi tutulu haldeyken) A'ya
# geri devrederse A.run_task kendi kilidini beklerken sonsuza kadar kilitlenir.
# Bu ContextVar aynı await zincirinde (aynı asyncio Task) taşındığı için
# dispatch() bir rolü zincirde zaten aktifken tekrar görürse döngüyü hemen
# reddeder — kilitlenmeye hiç girmeden.
_delegation_chain: ContextVar[tuple[AgentRole, ...]] = ContextVar(
    "_delegation_chain", default=()
)

# dispatch() için üst seviye zaman aşımı (saniye) — döngü tespiti kapsamayan
# diğer olası takılmalara karşı son çare koruması.
DISPATCH_TIMEOUT = float(os.getenv("MERT_SWARM_DISPATCH_TIMEOUT", "180"))


class DelegationCycleError(Exception):
    """delegate_to_agent zaten aktif olan bir role devretmeye çalışıldığında fırlatılır."""


class MaxToolIterationsError(Exception):
    """Bir görev MAX_TOOL_ITERATIONS turunda da tool-calling'i bitiremediğinde
    fırlatılır (sonsuz döngü koruması). Önceden run_task/stream_task bunu sade
    bir metin olarak dönüp/akıtıyordu — /api/chat 200 OK + başarılı gibi
    görünen bir cevap, /ws ise bunu normal stream_chunk'a karıştırıyordu.
    TimeoutError/DelegationCycleError ile AYNI muameleyi görmesi için
    (bkz. backend/api/app.py, PR #36) artık bir exception olarak fırlatılır."""


@asynccontextmanager
async def _delegation_guard(role: AgentRole):
    """`dispatch()` ve `stream_dispatch()`'in PAYLAŞTIĞI döngü tespiti + zaman
    aşımı koruması (Y2 bulgusu: stream_dispatch bu korumayı tekrarlamıyordu —
    WebSocket üzerinden de aynı A->B->A delegasyon döngüsüne girilebilirdi).
    """
    chain = _delegation_chain.get()
    if role in chain:
        path = " -> ".join(r.value for r in (*chain, role))
        raise DelegationCycleError(f"Delegasyon döngüsü tespit edildi: {path}")
    token = _delegation_chain.set((*chain, role))
    try:
        async with asyncio.timeout(DISPATCH_TIMEOUT):
            yield
    finally:
        _delegation_chain.reset(token)


def worktree_root_for(role: AgentRole) -> str | None:
    """Ajanın sandbox kök dizini — kod yazmayan ajanlar için None."""
    wt = AGENTS[role].worktree
    return f"{WORKTREES_BASE}/{wt}" if wt else None


# ── Kurşun geçirmez tool-calling: içerik tabanlı fallback ayrıştırıcı ───────
#
# Mert'in talimatı (canlı A40 doğrulamasındaki kritik bulgu üzerine): vLLM'in
# native `--tool-call-parser hermes`'i, Qwen2.5-Coder-32B-AWQ'nun fine-tune
# çıktısıyla her zaman eşleşmiyor — bu durumda `message.tool_calls` None/boş
# dönüyor ama model niyetini `content` alanına yazmış oluyor. roles.py'deki
# few-shot system prompt eki modelin doğru formatı üretme olasılığını
# artırır (katman 1); burası ise native parser'ın YAKALAYAMADIĞI durumlar
# için bir son çare (katman 2).
#
# İLK SÜRÜM sadece `<tool_call>`/`<tools>` etiketlerini arıyordu — ama canlı
# A40 testinde model ÜÇÜNCÜ bir varyant (`<|im_start|>\n{"name":...}\n`)
# üretti ve o da kaçırıldı. Model format konusunda tutarsız: tek bir sabit
# etikete güvenmek kırılgan. Bu yüzden artık ETİKETTEN TAMAMEN BAĞIMSIZ:
# content içinde HERHANGİ bir yerde (hangi etiketle sarılmış olursa olsun,
# ya da hiç sarılmamış olsa bile) dengeli süslü parantezli bir JSON nesnesi
# arıyoruz; sadece `"name"` alanı o role tanınan BİLİNEN bir tool adıyla
# eşleşenleri kabul ediyoruz (yanlış pozitifleri — rastgele bir JSON'un adı
# tesadüfen "name" olması gibi — bu şekilde eleriz).
def _iter_balanced_json_objects(text: str):
    """`text` içindeki her `{` başlangıcından, string içindeki kaçışlı/alıntılı
    süslü parantezleri doğru sayarak dengeli JSON nesnesi adaylarını yield eder.
    Saran etiket umursanmaz — `<tool_call>{...}</tool_call>`, `<tools>{...}</tools>`,
    `<|im_start|>{...}`, ya da düz metin ortasındaki `{...}`, hepsi yakalanır.
    """
    n = len(text)
    i = 0
    while i < n:
        if text[i] != "{":
            i += 1
            continue
        depth = 0
        in_string = False
        escape = False
        j = i
        while j < n:
            ch = text[j]
            if in_string:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_string = False
            else:
                if ch == '"':
                    in_string = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        yield i, j + 1, text[i:j + 1]
                        break
            j += 1
        else:
            return  # dengelenmemiş süslü parantez — metnin geri kalanı taranmaz
        i = j + 1


def _parse_fallback_tool_calls(
    content: str | None, known_tool_names: set[str] | None = None
) -> list[dict] | None:
    """`content` içinde, etiketten bağımsız olarak, `"name"` alanı bilinen bir
    tool adıyla eşleşen JSON nesnelerini tool-call olarak ayrıştırır (native
    `tool_calls` alanı boşken). `known_tool_names` verilmezse (ör. test
    kolaylığı) herhangi bir `name` alanı kabul edilir — üretimde her zaman
    o rolün görebildiği araç adları kümesi geçirilmelidir.
    """
    if not content:
        return None
    calls: list[dict] = []
    for _, _, raw in _iter_balanced_json_objects(content):
        try:
            obj = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(obj, dict):
            continue
        name = obj.get("name")
        if not name or not isinstance(name, str):
            continue
        if known_tool_names is not None and name not in known_tool_names:
            continue
        args = obj.get("arguments", {})
        calls.append({
            "id": f"fallback_{len(calls)}",
            "type": "function",
            "function": {
                "name": name,
                "arguments": args if isinstance(args, str) else json.dumps(args),
            },
        })
    return calls or None


def _strip_fallback_tool_call_json(content: str, known_tool_names: set[str] | None = None) -> str:
    """Fallback ayrıştırmadan sonra, history'e eklenecek assistant mesajından
    eşleşen ham JSON nesnelerini çıkarır (saran etiketler — varsa — metinde
    kalabilir, önemli olan model aynı tool-call JSON'unu bir sonraki turda
    tekrar görmemesi)."""
    spans: list[tuple[int, int]] = []
    for start, end, raw in _iter_balanced_json_objects(content):
        try:
            obj = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(obj, dict):
            continue
        name = obj.get("name")
        if not name or not isinstance(name, str):
            continue
        if known_tool_names is not None and name not in known_tool_names:
            continue
        spans.append((start, end))
    if not spans:
        return _strip_wrapper_tags(content).strip()
    out = []
    cursor = 0
    for start, end in spans:
        out.append(content[cursor:start])
        cursor = end
    out.append(content[cursor:])
    return _strip_wrapper_tags("".join(out)).strip()


_WRAPPER_TAG_RE = re.compile(
    r"</?tool_call>|</?tools>|<\|im_start\|>|<\|im_end\|>", re.IGNORECASE
)


def _strip_wrapper_tags(text: str) -> str:
    """JSON nesnesi çıkarıldıktan sonra geriye kalan boş saran etiketleri
    (`<tool_call></tool_call>`, `<tools></tools>`, `<|im_start|>` vb.) temizler
    — hangi etiketin kullanıldığı önceden bilinmediği için fallback ayrıştırıcı
    etiket-bağımsız çalışıyor, ama temiz bir history için artık boş etiketler
    ayrıca süpürülür."""
    return _WRAPPER_TAG_RE.sub("", text)


class LLMClient:
    """OpenAI-uyumlu LLM istemcisi (vLLM veya API)."""

    def __init__(self, base_url: str, api_key: str = "dummy", model: str = ""):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=300.0,
        )

    def set_model(self, model: str) -> None:
        """Aktif model değişince (bkz. backend/api/models.py) sonraki tüm
        chat/stream isteklerinin "model" alanını günceller — vLLM
        `--served-model-name` ile birebir eşleşmeli, yoksa 404 verir."""
        self.model = model

    async def chat(
        self,
        messages: list[dict],
        stream: bool = False,
        tools: list[dict] | None = None,
    ) -> dict | AsyncIterator[str]:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": stream,
        }
        if tools:
            payload["tools"] = tools
        resp = await self._client.post("/v1/chat/completions", json=payload)
        resp.raise_for_status()
        return resp.json()

    async def stream_chat(
        self, messages: list[dict], tools: list[dict] | None = None
    ) -> AsyncIterator[dict]:
        """OpenAI/vLLM streaming formatını ayrıştırır.

        İki tür olay yield eder: `{"type": "content", "text": ...}` (metin
        parçası) ve `{"type": "tool_calls", "tool_calls": [...]}` (stream
        `finish_reason: "tool_calls"` ile bitince, parça parça gelen
        `delta.tool_calls`'ların index bazında biriktirilmiş hali — vLLM/OpenAI
        her tool_call'ı birden çok chunk'a (id+name ilk chunk'ta, arguments
        parça parça) bölebilir, bu yüzden tek seferde gelmez.
        """
        payload = {"model": self.model, "messages": messages, "stream": True}
        if tools:
            payload["tools"] = tools
        tool_calls_acc: dict[int, dict] = {}
        async with self._client.stream("POST", "/v1/chat/completions", json=payload) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: ") or line == "data: [DONE]":
                    continue
                data = json.loads(line[6:])
                choice = data["choices"][0]
                delta = choice.get("delta", {})
                content = delta.get("content")
                if content:
                    yield {"type": "content", "text": content}
                for tc in delta.get("tool_calls") or []:
                    idx = tc.get("index", 0)
                    slot = tool_calls_acc.setdefault(
                        idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
                    )
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["function"]["arguments"] += fn["arguments"]
                if choice.get("finish_reason") == "tool_calls":
                    ordered = [tool_calls_acc[i] for i in sorted(tool_calls_acc)]
                    tool_calls_acc.clear()
                    yield {"type": "tool_calls", "tool_calls": ordered}

    async def close(self):
        await self._client.aclose()


class AgentRunner:
    """Tek bir ajanın çalışma döngüsü."""

    def __init__(self, role: AgentRole, llm: LLMClient, tool_call_parser: str = "hermes"):
        self.defn: AgentDef = AGENTS[role]
        self.llm = llm
        # FAZ 4 — model-switch: hangi few-shot ekinin sistem promptuna
        # eklendiği aktif vLLM tool-call-parser'ına bağlı (bkz. roles.system_prompt_for
        # — Qwen3-Coder'ın native qwen3_coder parser'ı hermes few-shot'uyla
        # saptırılırsa content:null/tool_calls boş dönüyordu, canlı A40 bulgusu).
        self.tool_call_parser = tool_call_parser
        self.history: list[dict] = [
            {"role": "system", "content": self._system_prompt()}
        ]
        self._status = "idle"
        self._current_task: str | None = None
        self._lock = asyncio.Lock()

    def _system_prompt(self) -> str:
        return system_prompt_for(self.defn.role, self.tool_call_parser)

    def set_tool_call_parser(self, tool_call_parser: str) -> None:
        """Model-switch sonrası (bkz. SwarmEngine.set_active_model) çağrılır.
        Konuşma geçmişini korur, sadece sistem mesajının içeriğini güncel
        aktif modele göre yeniden hesaplar."""
        self.tool_call_parser = tool_call_parser
        if self.history and self.history[0].get("role") == "system":
            self.history[0]["content"] = self._system_prompt()

    async def reset_history(self) -> None:
        """Geçmişi sistem promptu dışında tamamen temizler ("yeni konu" / Temiz
        Mod sıfırlaması). O an çalışan bir görev varsa onu bozmamak için aynı
        kilidi bekler — devam eden bir tool-calling döngüsünün ortasında
        history'nin altından çekilmesi karışık/geçersiz bir duruma yol açardı.
        """
        async with self._lock:
            self.history = [{"role": "system", "content": self._system_prompt()}]

    def _trim_history(self) -> None:
        """Sistem promptunu koru, geri kalanı MAX_HISTORY_MESSAGES ile sınırla (vLLM context limiti aşılmasın).

        Düz bir suffix-slice bir tool-calling grubunun (assistant(tool_calls) +
        N "tool" mesajı) ortasına denk gelebilir: grubu üreten assistant mesajı
        atılır ama ardındaki "tool" mesajları kalır — bu da bir sonraki LLM
        çağrısında tool_call_id'si karşılıksız kalan geçersiz bir history'ye yol
        açar. Kesimden sonra başta kalan yetim "tool" mesajlarını da düşürürüz.
        """
        system_msg = self.history[0]
        rest = self.history[1:]
        if len(rest) > MAX_HISTORY_MESSAGES:
            rest = rest[-MAX_HISTORY_MESSAGES:]
            while rest and rest[0].get("role") == "tool":
                rest = rest[1:]
        # Context Hygiene: son 6 mesaj dışındaki dev tool çıktılarını otomatik sıkıştır
        # (uzun sohbette 30B modelin bağlamı şişip kafası karışmasın).
        cutoff = max(0, len(rest) - 6)
        for idx in range(cutoff):
            msg = rest[idx]
            if msg.get("role") == "tool":
                content = msg.get("content")
                if isinstance(content, str) and len(content) > 1200:
                    dropped = len(content) - 650
                    rest[idx] = {
                        **msg,
                        "content": (
                            f"{content[:400]}\n"
                            f"... [bağlam temizliği: {dropped} karakter kısaltıldı] ...\n"
                            f"{content[-250:]}"
                        ),
                    }
        self.history = [system_msg, *rest]

    @property
    def status(self) -> str:
        return self._status

    @property
    def current_task(self) -> str | None:
        return self._current_task

    async def run_task(self, task_id: str, prompt: str) -> str:
        async with self._lock:
            self._status = "working"
            self._current_task = prompt[:60]
            await update_task(task_id, "running")
            self.history.append({"role": "user", "content": prompt})
            self._trim_history()
            role = self.defn.role
            tools = tools_for_role(role) or None
            known_tool_names = (
                {t.get("function", {}).get("name") for t in tools} - {None}
            ) if tools else None
            worktree_root = worktree_root_for(role)
            try:
                for _ in range(MAX_TOOL_ITERATIONS):
                    resp = await self.llm.chat(self.history, tools=tools)
                    message = resp["choices"][0]["message"]
                    tool_calls = message.get("tool_calls")
                    content = message.get("content") or ""
                    if not tool_calls:
                        # Native hermes parser'ı yakalayamamış olabilir (bkz.
                        # modül üstü not) — content'i fallback olarak tara.
                        fallback = _parse_fallback_tool_calls(content, known_tool_names)
                        if fallback:
                            tool_calls = fallback
                            content = _strip_fallback_tool_call_json(content, known_tool_names)
                    if not tool_calls:
                        self.history.append({"role": "assistant", "content": content})
                        await update_task(task_id, "done", result=content)
                        return content
                    self.history.append({
                        "role": "assistant",
                        "content": content or None,
                        "tool_calls": tool_calls,
                    })
                    for call in tool_calls:
                        name = call["function"]["name"]
                        try:
                            args = json.loads(call["function"]["arguments"] or "{}")
                        except (ValueError, TypeError) as e:
                            result = ToolResult(False, f"Geçersiz tool argümanı JSON: {e}", 400)
                        else:
                            result = await dispatch_tool_call(role, name, args, worktree_root)
                        self.history.append({
                            "role": "tool",
                            "tool_call_id": call.get("id", ""),
                            "content": json.dumps(result.to_dict()),
                        })
                    # Kasıtlı olarak _trim_history() burada ÇAĞRILMAZ (Mert'in
                    # "boşta kimse kalmasın" turunda bulunan risk): bir tek
                    # görevin kendi tool-calling döngüsü ortasında geçmişi
                    # kesmek, modelin birkaç adım önce okuduğu/yazdığı bir
                    # dosyanın sonucunu unutmasına yol açabilirdi (MAX_HISTORY_
                    # MESSAGES=24, bir iterasyonda birden çok tool_call varsa
                    # 8 iterasyonda kolayca aşılabiliyor). Kesme SADECE görev
                    # başında (yukarıda, önceki görevlerin geçmişini sınırlamak
                    # için) uygulanır — bkz. FAZ 3 amacı: RAM'de biriken TASK
                    # SAYISINI sınırlamak, tek bir görevin İÇİNİ değil.
                raise MaxToolIterationsError(
                    f"Maksimum tool-calling iterasyonu ({MAX_TOOL_ITERATIONS}) aşıldı."
                )
            except Exception as e:
                await update_task(task_id, "failed", result=str(e))
                raise
            finally:
                self._status = "idle"
                self._current_task = None

    async def stream_task(self, prompt: str) -> AsyncIterator[str]:
        """`run_task` ile aynı tool-calling döngüsü, akan metin olarak.

        Hangi aracın çağrıldığı ve sonucu `[tool_call]`/`[tool_result]`
        satırları olarak akışa karışır (masaüstü istemcide canlı görünür) —
        ayrı bir yapılandırılmış olay kanalı yok, WebSocket tarafı zaten düz
        metin akışı bekliyor (`app.py`'deki `stream_chunk`).
        """
        async with self._lock:
            self._status = "streaming"
            self.history.append({"role": "user", "content": prompt})
            self._trim_history()
            role = self.defn.role
            tools = tools_for_role(role) or None
            known_tool_names = (
                {t.get("function", {}).get("name") for t in tools} - {None}
            ) if tools else None
            worktree_root = worktree_root_for(role)
            try:
                for _ in range(MAX_TOOL_ITERATIONS):
                    content_parts: list[str] = []
                    tool_calls: list[dict] = []
                    async for event in self.llm.stream_chat(self.history, tools=tools):
                        if event["type"] == "content":
                            content_parts.append(event["text"])
                            yield event["text"]
                        elif event["type"] == "tool_calls":
                            tool_calls = event["tool_calls"]

                    full_text = "".join(content_parts)
                    if not tool_calls:
                        # Native hermes parser'ı yakalayamamış olabilir — akışın
                        # bittiği content'i fallback olarak tara (bkz. modül
                        # üstü not). Not: bu durumda ham <tool_call>/<tools>
                        # metni istemciye zaten akmış olur — geriye alınamaz,
                        # ama tool yine de doğru çalıştırılır.
                        fallback = _parse_fallback_tool_calls(full_text, known_tool_names)
                        if fallback:
                            tool_calls = fallback
                            full_text = _strip_fallback_tool_call_json(full_text, known_tool_names)

                    if not tool_calls:
                        self.history.append({"role": "assistant", "content": full_text})
                        return

                    self.history.append({
                        "role": "assistant",
                        "content": full_text or None,
                        "tool_calls": tool_calls,
                    })
                    for call in tool_calls:
                        name = call["function"]["name"]
                        yield f"\n[tool_call] {name}\n"
                        try:
                            args = json.loads(call["function"]["arguments"] or "{}")
                        except (ValueError, TypeError) as e:
                            result = ToolResult(False, f"Geçersiz tool argümanı JSON: {e}", 400)
                        else:
                            result = await dispatch_tool_call(role, name, args, worktree_root)
                        status = "ok" if result.ok else "hata"
                        yield f"[tool_result] {name}: {status} — {result.output[:200]}\n"
                        self.history.append({
                            "role": "tool",
                            "tool_call_id": call.get("id", ""),
                            "content": json.dumps(result.to_dict()),
                        })
                    # run_task'teki aynı gerekçeyle: görev içi iterasyonlar
                    # arasında _trim_history() ÇAĞRILMAZ (bkz. run_task notu).
                raise MaxToolIterationsError(
                    f"Maksimum tool-calling iterasyonu ({MAX_TOOL_ITERATIONS}) aşıldı."
                )
            finally:
                self._status = "idle"


class SwarmEngine:
    """12 ajanı yöneten ana motor."""

    def __init__(self, llm_base_url: str, model: str, api_key: str = "dummy"):
        self.llm = LLMClient(llm_base_url, api_key, model)
        # runpod/start_vllm_a40.sh'ın okuduğu AYNI env — backend ile vLLM'in
        # fiilen hangi tool-call-parser'la açıldığı her zaman tutarlı kalsın
        # diye (bkz. baslat.sh adım 3b: .env `set -a` ile kaynaklanıyor,
        # uvicorn de bu env'i görüyor).
        self.active_tool_call_parser = os.getenv("VLLM_TOOL_CALL_PARSER", "hermes")
        self.agents: dict[AgentRole, AgentRunner] = {}
        self._init_agents()

    def _init_agents(self):
        for role in AgentRole:
            self.agents[role] = AgentRunner(role, self.llm, self.active_tool_call_parser)

    def get_status_snapshot(self) -> dict:
        """Sağ panele gönderilecek anlık durum."""
        working, review, waiting, idle = [], [], [], []
        for role, runner in self.agents.items():
            entry = {
                "role": role.value,
                "display_name": AGENTS[role].display_name,
                "task": runner.current_task,
                "sandboxed": AGENTS[role].can_write_code,
                "worktree_root": worktree_root_for(role),
            }
            if runner.status == "working" or runner.status == "streaming":
                working.append(entry)
            elif runner.status == "review":
                review.append(entry)
            elif runner.status == "waiting":
                waiting.append(entry)
            else:
                idle.append(entry)
        return {
            "working": working,
            "review": review,
            "waiting": waiting,
            "idle": idle,
            "timestamp": time.time(),
        }

    async def reset_agent(self, role: AgentRole) -> None:
        """Tek bir ajanın RAM geçmişini temizler (Temiz Mod — "yeni konu" sinyali)."""
        await self.agents[role].reset_history()

    async def reset_all_agents(self) -> None:
        """Tüm ajanların RAM geçmişini temizler (ör. masaüstü "yeni sohbet" eylemi)."""
        await asyncio.gather(*(runner.reset_history() for runner in self.agents.values()))

    def set_active_model(self, model: str, tool_call_parser: str | None = None) -> None:
        """Model-switch sonrası (bkz. backend/api/models.py) paylaşılan
        LLMClient'in "model" alanını günceller — tüm ajanlar tek bir
        LLMClient örneğini paylaştığı için bu tek çağrı yeterli.

        `tool_call_parser` verilmişse (switch edilen modelin katalogdaki
        değeri) her ajanın efektif sistem promptu da buna göre yeniden
        hesaplanır — hermes few-shot eki SADECE hermes aktifken kalmalı,
        yoksa Qwen3-Coder gibi native-parser modellerde tool-calling'i
        bozuyor (bkz. roles.system_prompt_for, canlı A40 blocking bulgusu).
        """
        self.llm.set_model(model)
        if tool_call_parser and tool_call_parser != self.active_tool_call_parser:
            self.active_tool_call_parser = tool_call_parser
            for runner in self.agents.values():
                runner.set_tool_call_parser(tool_call_parser)

    async def dispatch(self, role: AgentRole, prompt: str) -> str:
        """Görevi ilgili ajana gönderir.

        `delegate_to_agent` ile tetiklenen iç içe devirlerde döngü (A->B->A)
        tespit edilirse hemen reddedilir (kilitlenme yerine) ve her çağrı
        `DISPATCH_TIMEOUT` ile sınırlıdır (ör. beklenmeyen/farklı bir takılma).
        Bu koruma `_delegation_guard` ile `stream_dispatch` ile PAYLAŞILIYOR.
        """
        async with _delegation_guard(role):
            task_id = await create_task(role.value, prompt[:80], {"prompt": prompt})
            runner = self.agents[role]
            return await runner.run_task(task_id, prompt)

    async def stream_dispatch(self, role: AgentRole, prompt: str) -> AsyncIterator[str]:
        """`dispatch()` ile aynı döngü tespiti + zaman aşımı korumasına sahip
        streaming karşılığı (WebSocket üzerinden de A->B->A delegasyon
        döngüsüne girilebildiği için `_delegation_guard` burada da zorunlu)."""
        async with _delegation_guard(role):
            runner = self.agents[role]
            async for chunk in runner.stream_task(prompt):
                yield chunk

    async def close(self):
        await self.llm.close()
