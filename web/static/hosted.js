"use strict";
const $ = id => document.getElementById(id);
let token = null, busy = false;
function node(tag,text,cls) {
  const n = document.createElement(tag);
  if (text) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
function show(data) {
  const pending = data.requests.filter(r => r.status === "pending");
  const resolved = data.requests.filter(r => r.status === "resolved");
  $("pending-count").textContent = pending.length;
  $("resolved-count").textContent = resolved.length;
  $("knowledge-count").textContent = Object.keys(data.knowledge).length;
  const conversation = $("conversation"); conversation.replaceChildren();
  if (!data.conversation.length) conversation.append(node("p","No questions yet.","empty"));
  for (const entry of data.conversation) {
    const turn = node("div",null,"turn");
    turn.append(node("small","Caller"),node("p",entry.question),node("small",entry.source,"source"),node("p",entry.reply));
    conversation.append(turn);
  }
  conversation.scrollTop = conversation.scrollHeight;
  const queue = $("queue"); queue.replaceChildren();
  if (!pending.length) queue.append(node("p","No pending requests.","empty"));
  for (const req of pending) {
    const card = node("div",null,"request");
    card.append(node("small","Awaiting supervisor"),node("h3",req.question),node("p",req.proposed));
    const button = node("button","Approve & learn"); button.type = "button";
    button.addEventListener("click", () => action({action:"resolve",id:req.id}));
    card.append(button); queue.append(card);
  }
  const history = $("history"); history.replaceChildren();
  if (!resolved.length) history.append(node("p","No resolved requests.","empty"));
  for (const req of resolved) {
    const row = node("div",null,"turn"); row.append(node("small","Resolved · callback preview"),node("h3",req.question),node("p",req.answer)); history.append(row);
  }
  const kb = $("knowledge"); kb.replaceChildren();
  for (const [q,a] of Object.entries(data.knowledge)) {
    const row = node("div",null,"kb-row"); row.append(node("strong",q),node("p",a)); kb.append(row);
  }
}
function toggle(on) {
  busy = on;
  for (const b of document.querySelectorAll("button")) b.disabled = on || !token;
}
async function send(path,body) {
  const headers = {"Content-Type":"application/json"};
  if (token) headers.Authorization = "Bearer " + token;
  const r = await fetch(path, {method:"POST",headers,body:JSON.stringify(body)});
  const data = await r.json();
  if (r.status === 401) token = null;
  if (!r.ok) throw new Error(data.error || "Request failed");
  return data;
}
async function start() {
  toggle(true);
  try {
    const data = await send("/api/session",{});
    token = data.token; show(data); $("status").textContent = "Session ready. Choose a question.";
  } catch(err) { $("status").textContent = err.message + " Reload to retry."; }
  finally { toggle(false); }
}
async function action(body) {
  if (busy || !token) return;
  toggle(true);
  try {
    show(await send("/api/action",body));
    $("status").textContent = body.action === "resolve" ? "Approved answer saved to the knowledge base. Ask the same question again." : body.action === "reset" ? "Session reset." : "Maya responded.";
  } catch(err) { $("status").textContent = err.message + (!token ? " Reload to retry." : ""); }
  finally { toggle(false); }
}
$("ask").addEventListener("click",() => action({action:"ask",scenario:$("scenario").value}));
$("reset").addEventListener("click",() => action({action:"reset"}));
start();
