-- Publish read-only snapshots to the SketchyBar agent status watcher.
local terminal = "com.superlogical.terminal"
local sessions = {}
local apps = { codex = "Codex", pi = "Pi", antigravity = "Antigravity" }
local visible = { working = true, blocked = true, done = true, error = true }

local function read_block(session_id, session_label, block)
  local block_id = block.block_id
  local target = { session_id = session_id, block_id = block_id }
  local report = rex.block.call(terminal, "program_status", target)
  local agents = {}
  local cwd
  local cwd_loaded = false
  local terminal_title
  local title_loaded = false
  for _, record in ipairs(report and report.records or {}) do
    local app = apps[record.app]
    if app and visible[record.state] then
      if not cwd_loaded then
        cwd_loaded = true
        local ok_proc, proc = pcall(rex.block.call, terminal, "process", target)
        if ok_proc and type(proc) == "table" then
          cwd = (proc.foreground and proc.foreground.cwd)
            or (proc.ancestors and proc.ancestors[1] and proc.ancestors[1].cwd)
        end
      end
      local record_title = record.title
      if (not record_title or record_title == "") and not title_loaded then
        title_loaded = true
        local ok_title, title = pcall(rex.block.call, terminal, "title", target)
        if ok_title and type(title) == "table" then
          terminal_title = title.title
        end
      end
      local id = "rex:" .. block_id .. "/" .. (record.id or "")
      agents[id] = {
        pane_id = id,
        session_id = session_id,
        session_label = session_label,
        block_id = block_id,
        window_id = block.window_id,
        client_id = block.owner,
        cwd = cwd,
        agent = record.app,
        agent_status = record.state,
        title = record_title,
        terminal_title = terminal_title,
        block_label = block.label,
        source = "Rex",
      }
    end
  end
  return agents
end

local function refresh_session(session_id, session_label)
  local existing = sessions[session_id]
  local label = session_label or (existing and existing.label)
  local snapshot = rex.session.list_blocks{ session_id = session_id }
  local blocks = {}
  for _, block in ipairs(snapshot and snapshot.blocks or {}) do
    if block.creator_name == terminal then
      blocks[block.block_id] = {
        meta = block,
        agents = read_block(session_id, label, block),
      }
    end
  end
  sessions[session_id] = { label = label, blocks = blocks }
end

local function emit()
  local agents = {}
  for _, session in pairs(sessions) do
    for _, block in pairs(session.blocks or {}) do
      for id, agent in pairs(block.agents) do
        agents[id] = agent
      end
    end
  end
  print(assert(rex.json.encode(agents)))
end

local function refresh_block(ctx)
  local session = sessions[ctx.session_id]
  local block = session and session.blocks and session.blocks[ctx.block_id]
  if block then
    block.agents = read_block(ctx.session_id, session.label, block.meta)
  else
    refresh_session(ctx.session_id)
  end
  emit()
end

if not rex.args.snapshot then
  rex.on("terminal.program_status_changed", refresh_block)
  rex.on("terminal.program_status_removed", refresh_block)
  for _, event in ipairs({ "block_created", "block_closed", "window_closed" }) do
    rex.on(event, function(ctx)
      refresh_session(ctx.session_id)
      emit()
    end)
  end
  rex.on("session_created", function(_, event)
    refresh_session(event.session.session_id, event.session.label)
    emit()
  end)
  rex.on("session_renamed", function(ctx, event)
    local session_id = (ctx and ctx.session_id) or (event and event.session and event.session.session_id)
    local label = (event and event.session and event.session.label) or (event and event.label)
    if session_id then
      refresh_session(session_id, label)
      emit()
    end
  end)
  rex.on("session_destroyed", function(_, event)
    sessions[event.session_id] = nil
    emit()
  end)
end

-- Subscribe before reading so events during initialization can refresh the snapshot.
local snapshot = assert(rex.call("session.attach_all", { event_scope = "all" }))
for _, session in ipairs(snapshot.sessions) do
  refresh_session(session.session_id, session.label)
end
emit()
