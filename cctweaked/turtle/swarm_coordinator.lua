-- Dashboard computer:
--   swarm_coordinator                 automatic setup and run (no config files)
--   swarm_coordinator --find-floor    same, and the next quarry starts each
--                                     chunk at the first diggable block found
--                                     down one column (asks for confirmation)
--   swarm_coordinator status          quarry and find-floor status
--   swarm_coordinator init|run|enable-station [config.json]   manual manifests
-- Search limit for --find-floor, in blocks below the bay (same as chunk_dig).
-- It is saved with the quarry, so editing it later does not change a quarry.
local MAX_FIND_DEPTH=384
local mode,path
local findFloorFlag=false
do
    local kept={}
    for _,a in ipairs({...}) do
        if a=="--find-floor" then
            if findFloorFlag then error("--find-floor was given more than once",0) end
            findFloorFlag=true
        elseif a:sub(1,2)=="--" then error("Unknown option "..a,0)
        else kept[#kept+1]=a end
    end
    mode,path=kept[1],kept[2]
end
mode=mode or "run"
local usage="Usage: swarm_coordinator [run] [--find-floor] | status | init|enable-station [config.json]"
assert(mode=="init" or mode=="run" or mode=="enable-station" or mode=="status",usage)
assert(not turtle,"Run the coordinator on a dashboard computer")
if findFloorFlag and (mode~="run" or path) then error("--find-floor only works with swarm_coordinator [run]",0) end
local dir=fs.getDir(shell.getRunningProgram())
local M=assert(loadfile(fs.combine(dir,"swarm_common.lua")))()
local Queue=assert(loadfile(fs.combine(dir,"swarm_patch_queue.lua")))()
local STATE="/.chunk_dig_swarm_coordinator"
-- A confirmed --find-floor waiting for the first turtle's define. It lets a
-- reboot (the startup tab runs plain swarm_coordinator) keep the setting.
local PENDING="/.chunk_dig_swarm_coordinator_find_floor"
local CONFIG=path or "/swarm_coordinator.json"
local state,commit,c

local function readPending()
    if not fs.exists(PENDING) then return end
    local h=fs.open(PENDING,"r")
    local value=textutils.unserialize(h.readAll() or "")
    h.close()
    assert(type(value)=="table" and type(value.maxDepth)=="number" and value.maxDepth%1==0
        and value.maxDepth>=2 and value.maxDepth<=4096,
        "Invalid "..PENDING.."; delete it and run swarm_coordinator --find-floor again")
    return {maxDepth=value.maxDepth}
end
local function describeFindFloor(ff)
    if not ff then return "off" end
    return ("on, up to %d blocks below the bay; only each chunk's starting column is checked"):format(ff.maxDepth)
end
local function floorSummary(s)
    local a=s.auto
    local lines={}
    if not (a and a.findFloor) then return lines end
    local b=s.box
    for k=1,a.chunks^2 do
        local f=a.floors[k]
        local where=f and f.at:gsub("^(%-?%d+),%-?%d+,(%-?%d+)$","x=%1 z=%2")
        if not f then lines[#lines+1]=("  chunk %d: column not searched yet"):format(k)
        elseif f.status=="searching" then
            lines[#lines+1]=("  chunk %d: searching column %s, confirmed air down to y=%d"):format(k,where,f.y)
        elseif f.status=="found" then
            lines[#lines+1]=("  chunk %d: mining started at y=%d (column %s; y=%d..%d skipped outside it)")
                :format(k,f.y,where,f.y+1,b.y1-1)
            if f.y==b.y1-1 then lines[#lines]=("  chunk %d: floor right below the top layer, nothing skipped"):format(k) end
        else
            lines[#lines+1]=("  chunk %d: STOPPED: search limit reached at y=%d with only air in column %s;"
                .." nothing below the top layer is mined"):format(k,f.y,where)
        end
    end
    return lines
end

local function manualConfig()
    local config=M.config(CONFIG)
    assert(type(config.workers)=="table" or config.allowAnyWorker==true,
        "configure workers or opt into a trusted open swarm")
    return config
end

-- Manual manifests (advanced use and older ledgers).
if mode=="init" then
    c=manualConfig()
    if c.workBox then
        assert(not c.work and type(c.workBox)=="table","choose work or workBox")
        local x,y,z=M.xyz(c.workBox.min)
        local u,v,w=M.xyz(c.workBox.max)
        assert(u>=x and v>=y and w>=z and (u-x+1)*(v-y+1)*(w-z+1)<=65536,
            "workBox must be ordered and contain at most 65536 cells")
        c.work={}
        for wx=x,u do for wy=y,v do for wz=z,w do
            c.work[#c.work+1]=M.key(wx,wy,wz)
        end end end
    end
    local initial=Queue.initial(c)
    state,commit=M.store(STATE,true)
    commit(initial)
    print("Created swarm ledger for "..initial.quarryId.."; run swarm_coordinator run")
    return
end
if mode=="run" and fs.isDir(STATE) and #fs.list(STATE)==0 then
    -- Rebooted between creating the ledger folder and its first write. Nothing
    -- was committed or answered, so the first turtle's retry defines it again.
    fs.delete(STATE)
end
if mode=="status" then
    if not fs.exists(STATE) then
        print("No quarry defined yet. Find-floor for the next quarry: "..describeFindFloor(readPending()))
        return
    end
    local s=Queue.unpack((M.store(STATE)))
    print("Swarm "..s.quarryId)
    if s.auto then
        local n=0
        for _ in pairs(s.active) do n=n+1 end
        print(("%d chunk(s) per side from bay %s down to y=%d; %d active assignment(s)")
            :format(s.auto.chunks,s.auto.bay,s.box.y0,n))
        print("Find-floor: "..describeFindFloor(s.auto.findFloor))
        for _,line in ipairs(floorSummary(s)) do print(line) end
    else print("Manual manifest; find-floor: off") end
    return
end
if fs.exists(STATE) then
    if findFloorFlag then
        error("--find-floor only applies when creating a new quarry. This quarry's find-floor setting is fixed;"
            .." run swarm_coordinator without it to resume",0)
    end
    -- A reboot right after the first define: the setting is in the ledger now.
    if fs.exists(PENDING) then fs.delete(PENDING) end
    state,commit=M.store(STATE)
    if state.auto then
        assert(mode=="run","automatic quarries need no enable-station step")
        c={quarryId=state.quarryId,manifestId=state.manifestId,dimension=state.dimension}
    else
        c=manualConfig()
        assert(state.quarryId==c.quarryId and state.manifestId==c.manifestId and state.dimension==c.dimension,
            "config does not match the saved quarry manifest")
        if mode=="enable-station" then
            commit(Queue.withStation(state,c.station,c.clearApproach))
            print("Shared station added to existing swarm; run swarm_coordinator run")
            return
        end
        assert(not c.station or state.station,"station is not installed in the ledger; run enable-station")
    end
else
    assert(mode=="run","No swarm ledger; run swarm_coordinator with no arguments for automatic setup")
end

-- Keep Rednet and other programs responsive during long searches of a large
-- ledger. Events that arrive meanwhile are put back in order.
local pendingFindFloor
if not state then
    pendingFindFloor=readPending()
    if findFloorFlag and not pendingFindFloor then
        -- Confirm once, here, so turtles never need to answer a prompt.
        print(("--find-floor: below the shared top layer, each chunk drops down one column through air and"
            .." starts mining at the first diggable block, at most %d blocks below the bay."):format(MAX_FIND_DEPTH))
        print("WARNING: only each chunk's starting column is checked. This cannot prove the rest of the chunk is"
            .." empty. Blocks elsewhere in the chunk above that level are skipped and never mined.")
        write("Type yes to continue: ")
        local answer=read()
        if type(answer)~="string" or answer:lower()~="yes" then
            error("--find-floor not confirmed; nothing was saved",0)
        end
        local h=fs.open(PENDING,"w")
        h.write(textutils.serialize({maxDepth=MAX_FIND_DEPTH}))
        h.close()
        pendingFindFloor={maxDepth=MAX_FIND_DEPTH}
    elseif findFloorFlag then print("--find-floor was already confirmed for the next quarry") end
end

Queue.yield=function()
    if not os.queueEvent then return end
    local backlog={}
    os.queueEvent("swarm_yield")
    while true do
        local ev=table.pack(os.pullEventRaw())
        if ev[1]=="swarm_yield" then break end
        if ev[1]=="terminate" then error("Terminated",0) end
        if ev[1]~="modem_message" then backlog[#backlog+1]=ev end
    end
    for _,ev in ipairs(backlog) do os.queueEvent(table.unpack(ev,1,ev.n)) end
end

-- Start again after a reboot. Existing startup logic is kept intact: the
-- hook opens a separate tab, then the old startup runs unchanged.
local HOOK=('if multishell then shell.openTab("/%s") end')
    :format((shell.getRunningProgram():gsub("^/+",""):gsub("%.lua$","")))
local function installStartup()
    if not multishell then
        print("Not an advanced computer: add swarm_coordinator to startup yourself to resume after reboots")
        return
    end
    if fs.isDir("/startup") then
        local p="/startup/00_swarm_coordinator.lua"
        if not fs.exists(p) then
            local h=fs.open(p,"w"); h.write(HOOK.."\n"); h.close()
            print("Added "..p)
        end
        return
    end
    local old=""
    if fs.exists("/startup.lua") then
        local h=fs.open("/startup.lua","r"); old=h.readAll() or ""; h.close()
    end
    if old:find(HOOK,1,true) then return end
    if old~="" and not fs.exists("/startup.lua.before_swarm") then
        local h=fs.open("/startup.lua.before_swarm","w"); h.write(old); h.close()
    end
    local h=fs.open("/startup.lua","w"); h.write(HOOK.."\n"..old); h.close()
    print("Added swarm_coordinator tab to /startup.lua (previous copy: /startup.lua.before_swarm)")
end

M.openModem()
rednet.host(M.protocol,"swarm_coordinator_"..os.getComputerID())
installStartup()

local function reply(sender,ident,m,result,why)
    rednet.send(sender,M.envelope(ident,{kind=m.kind,token=m.token,result=result,error=why}),M.protocol)
end
local function plain(why) return (tostring(why):gsub("^[^:]*:%d+: ","")) end
local function request(m)
    return type(m)=="table" and m.version==1 and type(m.token)=="string" and #m.token<=64
end
-- Workers that understand find-floor say so. Older workers would run a search
-- as ordinary digging, so a find-floor quarry refuses them.
local function capable(m) return type(m.caps)=="table" and m.caps.findFloor==1 end
local OUTDATED="This quarry uses find-floor; update chunk_dig_swarm (and swarm_common) on this turtle first"

if not state then
    print("Swarm coordinator "..os.getComputerID().." ready.")
    print("Find-floor for the next quarry: "..describeFindFloor(pendingFindFloor))
    print("First turtle, sitting in the bay: chunk_dig_swarm new <chunks>")
    local epoch=os.epoch and os.epoch("utc") or 0
    while not state do
        local sender,m=rednet.receive(M.protocol)
        if request(m) and m.kind=="define" and pendingFindFloor and not capable(m) then
            reply(sender,{},m,nil,OUTDATED)
        elseif request(m) and m.kind=="define" then
            local id=("swarm-%d-%.0f"):format(os.getComputerID(),epoch)
            local ok,built=pcall(Queue.define,{worker=sender,bay=m.bay,park=m.stage,heading=m.heading,
                chunks=m.chunks,bottom=m.bottom,quarryId=id,manifestId=id.."-auto",dimension="auto",
                findFloor=pendingFindFloor})
            if ok and fs.getFreeSpace then
                local need,free=Queue.diskNeeded(built),fs.getFreeSpace("/")
                if free~="unlimited" and free<need then
                    ok,built=false,("Coordinator disk too small: %d chunk(s) down to y=%d may need %d KB, %d KB free."
                        .." Use fewer chunks or a higher bottomY"):format(m.chunks,m.bottom,math.ceil(need/1024),
                        math.floor(free/1024))
                end
            end
            if ok then
                local _,save=M.store(STATE,true)
                save(Queue.pack(built))
                if fs.exists(PENDING) then fs.delete(PENDING) end
                state,commit=built,save
                c={quarryId=built.quarryId,manifestId=built.manifestId,dimension=built.dimension}
                print("Quarry defined by turtle "..sender..": "..m.chunks.." chunk(s) from "..m.bay)
                reply(sender,c,m,Queue.defineResult(state))
            else
                reply(sender,{},m,nil,plain(built))
            end
        elseif request(m) and m.kind=="join" then
            reply(sender,{},m,nil,"No quarry defined yet; run chunk_dig_swarm new <chunks> on the first turtle")
        end
    end
end

local q=Queue.open(state,commit)
print("Coordinating swarm "..state.quarryId.." on computer "..os.getComputerID())
local findFloor=q.state.auto and q.state.auto.findFloor
print("Find-floor: "..describeFindFloor(findFloor))
local function authorized(sender,stage)
    if q.state.auto then return q.state.parked[sender]==stage end
    local allowed=c.workers and c.workers[tostring(sender)]
    return allowed==stage or (c.allowAnyWorker==true and allowed==nil)
end
local function sameDefine(a,m)
    return m.bay==a.bay and m.heading==a.heading and m.chunks==a.chunks and m.bottom==a.bottom
end
while true do
    local sender,m=rednet.receive(M.protocol)
    if request(m) and q.state.auto and (m.kind=="define" or m.kind=="join") then
        local a=q.state.auto
        if m.kind=="define" then
            -- A first turtle that lost the reply receives the same answer again.
            if sender==a.definer and sameDefine(a,m) then reply(sender,c,m,Queue.defineResult(q.state))
            else reply(sender,c,m,nil,"Quarry already defined; place this turtle in the bay and run chunk_dig_swarm") end
        elseif findFloor and not capable(m) then reply(sender,c,m,nil,OUTDATED)
        else
            local result,why=q:join(sender,m.stage,m.fuel)
            if result or why then reply(sender,c,m,result,why) end
        end
    elseif request(m) and M.sameJob(c,m) and (m.kind=="sync" or m.kind=="depart")
        and q.state.revoked and q.state.revoked[sender]==m.id and not q.state.active[sender] then
        -- Its join was cancelled after it was picked up from the bay.
        reply(sender,c,m,nil,"join_revoked")
    elseif request(m) and (m.kind=="define" or m.kind=="join") then
        reply(sender,c,m,nil,"This coordinator runs a manual manifest; automatic setup is unavailable")
    elseif request(m) and M.sameJob(c,m) and type(m.stage)=="string" and authorized(sender,m.stage) then
        local result,why
        if m.kind=="claim" and findFloor and not capable(m) then
            why=OUTDATED
        elseif m.kind=="claim" then
            -- Safety net: stop handing out new work before the ledger can no
            -- longer be written. Finishes and service trips still go through.
            local free=fs.getFreeSpace and fs.getFreeSpace("/")
            q.diskLow=type(free)=="number" and free<2*(M.lastCommitSize or 0)+65536
            result,why=q:claim(sender,m.seq,m.stage,m.fuel)
        elseif m.kind=="service" then
            result,why=q:service(sender,m.seq,m.stage,m.fuel)
        elseif m.kind=="depart" then
            result,why=q:depart(sender,m.seq,m.stage,m.id)
        elseif m.kind=="finish" then
            -- Trusted worker emits this only from a persisted, disarmed terminal checkpoint.
            local g=q.state.active[sender]
            result,why=q:finish(sender,m.seq,m.stage,m.id,m.evidence,m.floor)
            if result and g and g.search and g.id==m.id then
                for _,line in ipairs(floorSummary(q.state)) do
                    if line:find("chunk "..g.chunk.k..":",1,true) then print("Find-floor"..line) end
                end
            end
        elseif m.kind=="sync" then
            local g=q.state.active[sender]
            local stage=g and (g.relocate and g.route[#g.route] or g.route[1])
            if not q.frozen and g and g.id==m.id and stage==m.stage then
                result={grant=g}
            else why="assignment_mismatch" end
        end
        if result or why then reply(sender,c,m,result,why) end
    end
end
