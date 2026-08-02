(() => {
  "use strict";

  let bearerToken = "";
  let conversationId = null;
  let runId = null;
  let assistantMessage = null;

  const tokenInput = document.querySelector("#token");
  const composer = document.querySelector("#composer");
  const messageInput = document.querySelector("#message");
  const messages = document.querySelector("#messages");
  const runState = document.querySelector("#run-state");
  const cancelButton = document.querySelector("#cancel");
  const toolCalls = document.querySelector("#tool-calls");
  const evidence = document.querySelector("#evidence");
  const approvals = document.querySelector("#approvals");
  const operation = document.querySelector("#operation");

  tokenInput.addEventListener("input", () => {
    bearerToken = tokenInput.value.trim();
  });

  composer.addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = messageInput.value.trim();
    if (!text || !bearerToken) {
      setRunState("Token and message required", "error");
      return;
    }
    try {
      if (!conversationId) {
        const conversation = await api("/v1/conversations", {
          method: "POST",
          body: JSON.stringify({ scope: { cluster_ids: [] } }),
        });
        conversationId = conversation.id;
      }
      appendMessage("You", text);
      assistantMessage = appendMessage("Agent", "");
      messageInput.value = "";
      const run = await api(`/v1/conversations/${conversationId}/messages`, {
        method: "POST",
        body: JSON.stringify({ text }),
      });
      runId = run.id;
      cancelButton.disabled = false;
      setRunState(run.status);
      await streamRun(run.id);
    } catch (error) {
      setRunState(error instanceof Error ? error.message : "Request failed", "error");
    }
  });

  cancelButton.addEventListener("click", async () => {
    if (!runId) return;
    try {
      const run = await api(`/v1/runs/${runId}/cancel`, { method: "POST" });
      setRunState(run.status);
      cancelButton.disabled = true;
    } catch (error) {
      setRunState(error instanceof Error ? error.message : "Cancel failed", "error");
    }
  });

  async function api(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      headers: {
        Authorization: `Bearer ${bearerToken}`,
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
    });
    if (!response.ok) {
      const failure = await response.json().catch(() => ({ detail: response.statusText }));
      throw new Error(failure.detail || "Request failed");
    }
    return response.json();
  }

  async function streamRun(id) {
    const response = await fetch(`/v1/runs/${id}/events`, {
      headers: { Authorization: `Bearer ${bearerToken}` },
    });
    if (!response.ok || !response.body) throw new Error("Event stream unavailable");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() || "";
      blocks.forEach(handleEventBlock);
      if (done) break;
    }
  }

  function handleEventBlock(block) {
    const dataLine = block.split("\n").find((line) => line.startsWith("data:"));
    if (!dataLine) return;
    const event = JSON.parse(dataLine.slice(5).trim());
    setRunState(event.type.replaceAll("_", " "));
    if (event.type === "message_delta" && assistantMessage) {
      assistantMessage.textContent += event.text || "";
    }
    if (event.type === "tool_call_proposed") renderToolCall(event);
    if (event.type === "tool_call_completed") renderToolResult(event);
    if (event.type === "approval_needed") renderApproval(event.request || {});
    renderEvidence(event.evidence || event.evidence_refs || []);
    if (event.operation) renderOperation(event.operation);
    if (["run_finished", "run_failed", "run_cancelled"].includes(event.type)) {
      cancelButton.disabled = true;
    }
  }

  function appendMessage(author, text) {
    const card = document.createElement("article");
    card.className = "message-card";
    const label = document.createElement("strong");
    label.textContent = author;
    const content = document.createElement("p");
    content.textContent = text;
    card.append(label, content);
    messages.append(card);
    return content;
  }

  function renderToolCall(event) {
    const card = createCard(event.tool_name || "Tool call");
    const args = document.createElement("pre");
    args.textContent = JSON.stringify(event.arguments || {}, null, 2);
    card.append(args);
    card.dataset.callId = event.call_id || "";
    toolCalls.append(card);
  }

  function renderToolResult(event) {
    const card = createCard(`${event.tool_name || "Tool"} result`);
    const output = document.createElement("pre");
    output.textContent =
      typeof event.result === "string" ? event.result : JSON.stringify(event.result, null, 2);
    card.append(output);
    toolCalls.append(card);
    const refs = event.result && typeof event.result === "object" ? event.result.evidence_refs : [];
    renderEvidence(refs || []);
  }

  function renderEvidence(refs) {
    for (const item of refs) {
      const uri = typeof item === "string" ? item : item && item.uri;
      if (typeof uri !== "string" || !uri.startsWith("evidence://")) continue;
      const link = document.createElement("a");
      link.className = "evidence-link";
      link.href = uri;
      link.textContent = uri;
      evidence.append(link);
    }
  }

  function renderApproval(request) {
    const approvalId = request.approval_id || request.id;
    if (typeof approvalId !== "string" || !approvalId) return;
    const card = createCard("Approval required");
    const description = document.createElement("p");
    description.textContent = JSON.stringify(request);
    const actions = document.createElement("div");
    actions.className = "approval-actions";
    for (const approved of [true, false]) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = approved ? "button primary" : "button secondary";
      button.textContent = approved ? "Approve" : "Reject";
      button.addEventListener("click", async () => {
        await api(`/v1/approvals/${encodeURIComponent(approvalId)}/decision`, {
          method: "POST",
          body: JSON.stringify({ approved }),
        });
        button.textContent = approved ? "Approved" : "Rejected";
        actions.querySelectorAll("button").forEach((item) => {
          item.disabled = true;
        });
      });
      actions.append(button);
    }
    card.append(description, actions);
    approvals.append(card);
  }

  function renderOperation(value) {
    operation.replaceChildren();
    operation.className = "outcome-card";
    const title = document.createElement("strong");
    title.textContent = `${value.tool_name}: ${value.status}`;
    const outcome = document.createElement("p");
    outcome.textContent = value.outcome || "Pending";
    operation.append(title, outcome);
  }

  function createCard(titleText) {
    const card = document.createElement("article");
    card.className = "activity-card";
    const title = document.createElement("strong");
    title.textContent = titleText;
    card.append(title);
    return card;
  }

  function setRunState(text, tone = "") {
    runState.textContent = text;
    runState.dataset.tone = tone;
  }
})();
