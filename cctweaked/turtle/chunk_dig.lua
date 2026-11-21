-- chunk_dig <chunks> [job name] [north|east|south|west] [--find-floor]
-- chunk_dig archive | new <chunks> [job name] [north|east|south|west] [--find-floor]
-- chunk_dig resume | auto | status | resolve <generation> <before|after>
-- chunk_dig migrate-shared  (existing back/top job, safely stopped at home)
-- Stand at the original base to start. The first mined layer is below home.
-- --find-floor (new jobs only, asks for confirmation): drop down the starting
-- column through air and start the quarry at the first diggable block found,
-- at most MAX_FIND_DEPTH blocks below home. Only that column is checked.
local OUTPUT_SIDE = "back"
local FUEL_SIDE = "back"
local MAX_FIND_DEPTH = 384
local SAFETY_MARGIN = 32
local MIN_PROGRESS = 64
local RETRY_SECONDS = 5
-- Item IDs never burned, even though turtle.refuel accepts them. Any other
-- item the turtle can burn counts as fuel, e.g.
-- {["minecraft:oak_log"]=true, ["minecraft:chest"]=true}
local FUEL_EXCLUDE = {}

local args = {...}
if not turtle then error("Run chunk_dig on a mining turtle", 0) end
local DIR, VERSION = "/.chunk_dig", 1
local PROTOCOL = "turtle_quarry_v1"
local sides = {front=0, right=1, back=2, left=3, top=true}
local sideNames = {[0]="front","right","back","left"}
local cardinal = {north=0, east=1, south=2, west=3}
local DX, DZ = {[0]=1, 0, -1, 0}, {[0]=0, 1, 0, -1}
local WX, WZ = {[0]=0, 1, 0, -1}, {[0]=-1, 0, 1, 0}
local HOME = {x=0, y=0, z=0, h=0}
local KM = 100000
local S, generation, pending, side
local status, detail, reserve = "starting", "", 0
local verifiedPose = false
local lastSend, lastGpsTry, gpsFix, motionCount = -math.huge, -math.huge, nil, 0
local handlers = {}
local COAL_BLOCK = "minecraft:coal_block"
local fuelValues = {["minecraft:coal_block"]=800, ["minecraft:coal"]=80,
    ["minecraft:charcoal"]=80, ["minecraft:lava_bucket"]=1000, ["minecraft:blaze_rod"]=120}

local function fail(s) error(s, 0) end
local function recovery(s) fail("RECOVERY: " .. s) end
local function integer(n, lo, hi)
    return type(n) == "number" and n % 1 == 0 and n >= lo and n <= hi
end
local function K(x, z) return x * KM + z end
local function xz(k) return math.floor(k / KM), k % KM end
local function point(x, y, z) return {x=x, y=y, z=z} end
local function same(a, b) return a.x == b.x and a.y == b.y and a.z == b.z end
local function pose(x, y, z, h) return {x=x, y=y, z=z, h=h} end
local function adjacent(a, b)
    return math.abs(a.x-b.x) + math.abs(a.y-b.y) + math.abs(a.z-b.z) == 1
end
local function fuel()
    local n = turtle.getFuelLevel()
    return n == "unlimited" and math.huge or n
end
local function limit()
    local n = turtle.getFuelLimit()
    return n == "unlimited" and math.huge or n
end
local function inBox(x, z) return x >= 0 and z >= 0 and x < side and z < side end
local function validPoint(p, heading)
    return type(p) == "table" and integer(p.x, 0, side-1) and integer(p.z, 0, side-1)
        and integer(p.y, -30000000, 0) and (p.y < 0 or same(p, HOME))
        and (not heading or integer(p.h, 0, 3))
end
local function validWorld(p)
    return type(p) == "table" and integer(p.x,-30000000,30000000)
        and integer(p.y,-30000000,30000000) and integer(p.z,-30000000,30000000)
end
local function world(p)
    local a = S.anchor
    local r = (a.h + 1) % 4
    return point(a.x + p.x*WX[a.h] + p.z*WX[r], a.y + p.y,
        a.z + p.x*WZ[a.h] + p.z*WZ[r])
end
local function locate(timeout)
    local x,y,z = gps.locate(timeout)
    local p = point(x,y,z)
    return validWorld(p) and p or nil
end

local function telemetry(force)
    local now = os.clock()
    if not force and now-lastSend < 2 then return end
    lastSend = now
    local modem = peripheral.find("modem", function(_,m)
        return type(m.isWireless) == "function" and m.isWireless()
    end)
    if not modem then return end
    local n = peripheral.getName(modem)
    if not rednet.isOpen(n) then rednet.open(n) end
    if verifiedPose and now-lastGpsTry >= 15 then
        lastGpsTry = now
        local p = locate(0.5)
        if p then gpsFix = {point=p, time=os.clock(), move=motionCount} end
    end
    local g
    if verifiedPose and gpsFix then
        g = point(gpsFix.point.x,gpsFix.point.y,gpsFix.point.z)
        g.age, g.moved = os.clock()-gpsFix.time, gpsFix.move ~= motionCount
    end
    local used, items = 0, 0
    for i=1,16 do
        local count = turtle.getItemCount(i)
        if count > 0 then used = used+1 end
        items = items+count
    end
    local s, c = S or {}, S and S.cur or {}
    rednet.broadcast({
        type="quarry", version=1, id=os.getComputerID(),
        name=s.name or os.getComputerLabel() or ("Quarry " .. os.getComputerID()),
        status=status, detail=detail, fuelType=s.lastFuel or "none consumed yet",
        fuel=turtle.getFuelLevel(), fuelLimit=turtle.getFuelLimit(),
        reserve=fuel() == math.huge and 0 or reserve,
        job={chunks=s.chunks, side=side, area=side and side*side, layer=s.layer,
            layerCleared=c.count, layerBlocked=c.nblocked, layerSkipped=c.skipped,
            regions=c.regions and #c.regions, cells=s.total, trips=s.trips,
            findFloor=s.findFloor and s.findFloor.maxDepth or nil, firstLayer=s.firstLayer},
        inventory={usedSlots=used,totalSlots=16,emptySlots=16-used,items=items,percent=100*used/16},
        location={relative=verifiedPose and s.pos or nil,
            heading=verifiedPose and s.pos.h or nil, uncertain=not verifiedPose,
            gps=g, gpsAge=g and g.age},
    }, PROTOCOL)
end
local function announce(st, msg)
    msg = msg or ""
    if st ~= status or msg ~= detail then
        status, detail = st, msg
        print(st .. (msg ~= "" and ": " .. msg or ""))
        telemetry(true)
    else telemetry() end
end

-- Checkpoints alternate between two committed files. A partially written .tmp
-- never becomes authoritative. A corrupt *committed* file is not silently
-- bypassed: the older copy might precede a physical move or completion.
local function checksum(s)
    local a,b = 1,0
    for i=1,#s do a=(a+s:byte(i))%65521; b=(b+a)%65521 end
    return a*65536+b
end
local function readRecord(path, kind)
    local f, why = fs.open(path, "r")
    if not f then recovery("Cannot read " .. path .. ": " .. tostring(why)) end
    local content = f.readAll() or ""; f.close()
    local ver,k,sum,payload = content:match("^QUARRY (%d+) (%a+) (%d+)\n(.*)$")
    if tonumber(ver) ~= VERSION or k ~= kind or tonumber(sum) ~= checksum(payload or "") then
        recovery("Corrupt or incompatible " .. path .. "; preserve " .. DIR .. " for inspection")
    end
    local data = textutils.unserialize(payload)
    if type(data) ~= "table" then recovery("Invalid record " .. path) end
    return data
end
local function publish(path, kind, data, pair)
    local payload = textutils.serialize(data, {compact=true, allow_repetitions=true})
    local tmp = path .. ".tmp"
    local f, why = fs.open(tmp, "w")
    if not f then recovery("Cannot stage " .. path .. ": " .. tostring(why)) end
    local content=("QUARRY %d %s %.0f\n"):format(VERSION,kind,checksum(payload)) .. payload
    f.write(content); f.close()
    local check, err=fs.open(tmp,"r")
    if not check then recovery("Cannot verify " .. tmp .. ": " .. tostring(err)) end
    local written=check.readAll(); check.close()
    if written~=content then recovery("Staged write did not verify: " .. tmp) end
    if pair and not fs.exists(DIR .. "/paired") then fs.makeDir(DIR .. "/paired") end
    if fs.exists(path) then fs.delete(path) end
    fs.move(tmp, path)
end

-- Pack the two layer maps in rows and store routes as a start point plus
-- unit directions. This keeps frequent snapshots under the turtle's
-- disk quota for ordinary footprints, including fragmented bedrock.
local alphabet="0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_"
local digits={}
for i=1,#alphabet do digits[alphabet:sub(i,i)]=i-1 end
local routeCache=setmetatable({},{__mode="k"})
local pathDX,pathDY,pathDZ={1,-1,0,0,0,0},{0,0,1,-1,0,0},{0,0,0,0,1,-1}
local function encodeRoute(path)
    if routeCache[path] then return routeCache[path] end
    local bytes={}
    for i=2,#path do
        local a,b=path[i-1],path[i]
        for d=1,6 do
            if b.x-a.x==pathDX[d] and b.y-a.y==pathDY[d] and b.z-a.z==pathDZ[d] then
                bytes[#bytes+1]=tostring(d); break
            end
        end
    end
    local packed={first=path[1],steps=table.concat(bytes)}
    if #packed.steps~=#path-1 then fail("Cannot encode a non-adjacent path") end
    routeCache[path]=packed
    return packed
end
local function decodeRoute(p)
    if type(p)~="table" or not validPoint(p.first) or type(p.steps)~="string" then
        recovery("Invalid encoded path")
    end
    local path={p.first}
    for i=1,#p.steps do
        local d=p.steps:byte(i)-48
        if not pathDX[d] then recovery("Invalid encoded path step") end
        local a=path[i]
        path[i+1]=point(a.x+pathDX[d],a.y+pathDY[d],a.z+pathDZ[d])
    end
    routeCache[path]=p
    return path
end
local function cellWidth()
    local max,width=2*side^4+2*side^2+3,1
    while max>=64 do width=width+1; max=math.floor(max/64) end
    return width
end
local function rowSize() return side*cellWidth() end
local function cellCode(v)
    local n,bytes=v+2,{}
    for i=cellWidth(),1,-1 do
        local idx=n%64+1
        bytes[i]=alphabet:sub(idx,idx); n=math.floor(n/64)
    end
    return table.concat(bytes)
end
local function setCell(c,x,z,v)
    c.cells[K(x,z)]=v
    local rows=c.rows
    if not rows then
        rows={}; c.rows=rows
        local blank=cellCode(0):rep(side)
        for i=1,side do rows[i]=blank end
    end
    local width=cellWidth()
    local row=rows[z+1]
    rows[z+1]=row:sub(1,x*width) .. cellCode(v) .. row:sub((x+1)*width+1)
end
local function copy(t)
    local out={}
    for k,v in pairs(t) do out[k]=v end
    return out
end
local function packLayer(c)
    if not c then return end
    local p=copy(c)
    p.cells,p.rows=table.concat(c.rows),nil
    p.regions={}
    for i,r in ipairs(c.regions) do p.regions[i]={entry=r.entry,up=encodeRoute(r.up)} end
    return p
end
local function unpackLayer(c)
    if not c then return end
    if type(c)~="table" or type(c.cells)~="string" or #c.cells~=side*rowSize()
        or type(c.regions)~="table" then recovery("Invalid encoded quarry layer") end
    local packed,width=c.cells,cellWidth()
    c.cells,c.rows={},{}
    local index=1
    for z=0,side-1 do
        c.rows[z+1]=packed:sub(index,index+side*width-1)
        for x=0,side-1 do
            local code=0
            for _=1,width do
                local d=digits[packed:sub(index,index)]
                if not d then recovery("Invalid encoded quarry cell") end
                code=code*64+d; index=index+1
            end
            if code~=2 then c.cells[K(x,z)]=code-2 end
        end
    end
    for _,r in ipairs(c.regions) do
        if type(r)~="table" then recovery("Invalid encoded region") end
        r.up=decodeRoute(r.up)
    end
end
local function packJob()
    local s=copy(S)
    s.cur,s.par,s.tasks=packLayer(S.cur),packLayer(S.par),{}
    for i,t in ipairs(S.tasks) do
        local p=copy(t)
        if t.path then p.path=encodeRoute(t.path) end
        if t.up then p.up=encodeRoute(t.up) end
        s.tasks[i]=p
    end
    return s
end
local function unpackJob(s)
    unpackLayer(s.cur); unpackLayer(s.par)
    for _,t in ipairs(s.tasks) do
        if type(t)~="table" then recovery("Invalid encoded task") end
        if t.path then t.path=decodeRoute(t.path) end
        if t.up then t.up=decodeRoute(t.up) end
    end
end
local function checkpoint()
    local nextGen = generation+1
    publish(DIR .. "/" .. nextGen%2, "state", {seq=nextGen, job=packJob()},nextGen==2)
    generation = nextGen
end
local function verifyRoute(path)
    if type(path) ~= "table" or #path < 1 then return false end
    for i,p in ipairs(path) do
        if not validPoint(p) or (i > 1 and not adjacent(path[i-1],p)) then return false end
    end
    return true
end
local function verifyLayer(c, depth)
    if type(c) ~= "table" or c.y ~= -depth or type(c.cells) ~= "table"
        or type(c.regions) ~= "table" or #c.regions == 0
        or not integer(c.count,1,side*side) or not integer(c.nblocked,0,side*side)
        or not integer(c.skipped,0,side*side) then return false end
    -- Positive values encode distance + region + candidate flag; -1 means
    -- blocked and -2 means dug from below (not part of a safe travel route).
    local seen, blocked = 0,0
    for k,v in pairs(c.cells) do
        if not integer(k,0,(side-1)*(KM+1)) or not inBox(xz(k))
            or not integer(v,-2,2*side^4+2*side^2+1) or v == 0 then return false end
        if v > 0 then
            local region = math.floor(v/2) % (side*side+1)
            if not c.regions[region] then return false end
            seen=seen+1
        elseif v == -1 then blocked=blocked+1 end
    end
    if seen ~= c.count or blocked ~= c.nblocked then return false end
    for _,r in ipairs(c.regions) do
        if type(r) ~= "table" or not validPoint(r.entry) or r.entry.y ~= c.y
            or (c.cells[K(r.entry.x,r.entry.z)] or 0) <= 0
            or not verifyRoute(r.up) or not adjacent(r.entry,r.up[1])
            or r.up[1].y ~= c.y+1 or not same(r.up[#r.up],HOME) then return false end
    end
    return true
end
local validTask
local function validateState(r)
    local s = r.job
    if not integer(r.seq,1,2^52) or type(s) ~= "table"
        or s.owner ~= os.getComputerID() or not integer(s.chunks,1,64)
        or not integer(s.created,1,2^52)
        or type(s.name) ~= "string" or #s.name > 200
        or not sides[s.output] or not sides[s.fuel]
        -- Retain the old dock name as opaque checkpoint metadata, not as routing.
        or (s.barrel~=nil and (s.output~=s.fuel or type(s.barrel)~="string"))
        or (s.sharedMigration~=nil and (s.output~="back" or s.fuel~="back"
            or not integer(s.sharedMigration,1,r.seq-1)))
        or not integer(s.margin,0,1000000) or not integer(s.progress,1,1000000)
        or not integer(s.retry,1,3600) or not integer(s.layer,0,30000000)
        or not integer(s.total,0,2^52) or not integer(s.trips,0,2^52)
        or type(s.lastFuel) ~= "string" or type(s.tasks) ~= "table"
        or (s.done ~= true and s.done ~= false)
        or (s.result ~= nil and type(s.result) ~= "boolean")
        or (s.anchor and (not validWorld(s.anchor) or not integer(s.anchor.h,0,3)))
        or (s.findFloor~=nil and (type(s.findFloor)~="table" or not integer(s.findFloor.maxDepth,1,4096)))
        or (s.firstLayer~=nil and (not s.findFloor or not integer(s.firstLayer,1,s.findFloor.maxDepth+1)))
        or (s.findFloor and s.layer>0 and s.firstLayer==nil) then
        recovery("Checkpoint metadata is invalid or belongs to another turtle")
    end
    side = s.chunks*16
    unpackJob(s)
    -- A find-floor job starts mining at firstLayer; layers above it were
    -- skipped, so the first mined layer has no parent layer.
    local first=s.firstLayer or 1
    if not validPoint(s.home,true) or not same(s.home,HOME) or s.home.h~=0
        or not validPoint(s.pos,true)
        or (s.layer == 0 and (s.cur ~= nil or s.par ~= nil))
        or (s.layer > 0 and s.layer < first)
        or (s.layer > 0 and not verifyLayer(s.cur,s.layer))
        or (s.layer < first+1 and s.par ~= nil)
        or (s.layer >= first+1 and not verifyLayer(s.par,s.layer-1))
        or (s.done and (#s.tasks ~= 0 or not same(s.pos,HOME) or s.pos.h ~= 0))
        or (not s.done and (#s.tasks < 1 or #s.tasks > 16
            or type(s.tasks[1]) ~= "table" or s.tasks[1].kind ~= "job")) then
        recovery("Invalid checkpoint pose, layer, or execution stack")
    end
    for i,t in ipairs(s.tasks) do
        if not validTask(t,i) then recovery("Invalid checkpoint task at depth " .. i) end
        if t.sharedFuelSlot and s.output~=s.fuel then recovery("Invalid shared fuel buffer") end
        if t.intake and (s.output~=s.fuel or t.sharedFuelSlot) then recovery("Invalid shared fuel intake record") end
        if t.kind=="floor" and (not s.findFloor or i~=2 or s.layer~=0
            or #t.path-1>s.findFloor.maxDepth) then recovery("Invalid find-floor search record") end
    end
    local t=s.tasks[#s.tasks]
    if t then
        if t.kind=="walk" then
            local at=t.path[t.i-(t.moved and 0 or 1)]
            if not at or not same(at,s.pos) then recovery("Walk cursor disagrees with saved pose") end
        elseif t.kind=="mine" then
            if (t.moved and (t.mode=="below" or not same(t.p,s.pos)))
                or (not t.moved and not adjacent(t.p,s.pos)) then recovery("Mine target disagrees with saved pose") end
        elseif t.kind=="base" and not same(s.pos,HOME) then recovery("Base step has non-home pose")
        elseif t.kind=="floor" then
            local e=t.path[#t.path]
            local below=point(0,e.y-1,0)
            local ok=(t.stage=="stopped" and same(s.pos,HOME))
                or (t.stage=="search" and same(s.pos,t.moved and below or e))
                or (t.stage=="land" and (same(s.pos,e) or same(s.pos,below)))
            if not ok then recovery("Find-floor position disagrees with the saved descent route") end
        end
    end
end
local function readState()
    local latest, older
    for i=0,1 do
        local path = DIR .. "/" .. i
        if fs.exists(path) then
            local r = readRecord(path,"state")
            validateState(r)
            if r.seq%2 ~= i then recovery("Checkpoint in wrong generation slot") end
            if not latest or r.seq > latest.seq then older,latest=latest,r
            else older=r end
        end
    end
    if latest and older and latest.seq ~= older.seq+1 then recovery("Checkpoint generations disagree") end
    if latest and older then
        local new,old=latest.job,older.job
        local migrated=old.output=="back" and old.fuel=="top" and new.fuel=="back"
            and new.sharedMigration==older.seq and same(old.pos,HOME) and same(new.pos,HOME)
            and old.pos.h==new.pos.h and not old.done and not new.done
        if new.created~=old.created or new.chunks~=old.chunks or new.output~=old.output
            or (new.fuel~=old.fuel and not migrated)
            or (old.barrel and new.barrel~=old.barrel)
            or (new.sharedMigration~=old.sharedMigration and not migrated)
            or (new.findFloor==nil)~=(old.findFloor==nil)
            or (new.findFloor and new.findFloor.maxDepth~=old.findFloor.maxDepth) then
            recovery("Checkpoint copies belong to different jobs or configurations")
        end
    end
    if latest and not older and (latest.seq>1 or fs.exists(DIR .. "/paired"))
        and not fs.exists(DIR .. "/" .. (latest.seq+1)%2 .. ".tmp") then
        recovery("A committed checkpoint is missing without an interrupted replacement; preserve " .. DIR)
    end
    if not latest and fs.exists(DIR) then recovery("No committed checkpoint in " .. DIR) end
    return latest
end

local function archiveState()
    if not fs.exists(DIR) then return false end
    if not fs.isDir(DIR) then fail("Cannot archive " .. DIR .. ": not a directory") end
    local prefix=DIR:sub(2) .. "-archive-"
    local highest="0"
    for _,name in ipairs(fs.list("/")) do
        local n=name:sub(1,#prefix)==prefix and name:sub(#prefix+1)
        if n and n:match("^%d+$") then
            n=n:gsub("^0+","")
            if #n>#highest or (#n==#highest and n>highest) then highest=n end
        end
    end
    -- Increment the decimal suffix without rounding large numbers.
    local head,nines=highest:match("^(.-)(9*)$")
    local nextSuffix=(head=="" and "1" or head:sub(1,-2) .. (tonumber(head:sub(-1))+1))
        .. ("0"):rep(#nines)
    local dest="/" .. prefix .. (#nextSuffix==1 and "0" or "") .. nextSuffix
    if fs.exists(dest) then fail("Cannot archive " .. DIR .. ": " .. dest .. " already exists") end
    local ok,why=pcall(fs.move,DIR,dest)
    if not ok then fail("Cannot archive " .. DIR .. ": " .. tostring(why)) end
    print("Archived quarry job to " .. dest)
    return true
end

local function task() return S.tasks[#S.tasks] end
local function push(kind,t)
    t = t or {}; t.kind=kind; S.tasks[#S.tasks+1]=t
    return true
end
local function pop(result)
    S.tasks[#S.tasks]=nil; S.result=result
    return true
end
local function result()
    local r=S.result; S.result=nil; return r
end
local function target(dir,p)
    if dir == "up" then return point(p.x,p.y+1,p.z) end
    if dir == "down" then return point(p.x,p.y-1,p.z) end
    return point(p.x+DX[p.h],p.y,p.z+DZ[p.h])
end
local function dirAPI(prefix,dir)
    return turtle[prefix .. (dir == "up" and "Up" or dir == "down" and "Down" or "")]
end
local function isTurtle(block)
    return block.name=="computercraft:turtle_normal" or block.name=="computercraft:turtle_advanced"
        or (block.tags and block.tags["computercraft:turtle"]==true)
end
local function inspectTarget(dir)
    local inspect=dirAPI("inspect",dir)
    local present,block=inspect()
    local waited=false
    while present and isTurtle(block) do
        waited=true
        local p=target(dir,S.pos)
        announce("waiting_turtle",("%s blocked by %s at %d,%d,%d; rechecking in 60s")
            :format(dir=="forward" and "front" or dir,block.name,p.x,p.y,p.z))
        local deadline=os.clock()+60
        while os.clock()<deadline do
            sleep(math.min(5,deadline-os.clock()))
            if os.clock()<deadline then telemetry() end
        end
        -- Only inspect this same face. Do not dispatch, change the route,
        -- or write a checkpoint while the blocker is being polled.
        present,block=inspect()
    end
    return present,block,waited
end
local function afterPose(op,p)
    if op == "right" or op == "left" then
        return pose(p.x,p.y,p.z,(p.h+(op == "right" and 1 or 3))%4)
    end
    local a=target(op,p); a.h=p.h; return a
end
local function motion(op)
    local old = S.pos
    local after = afterPose(op,old)
    if not validPoint(after,true) then fail("Unsafe motion outside footprint") end
    local move = op ~= "right" and op ~= "left"
    if move then
        local present,block,waited=inspectTarget(op)
        if waited or present then return nil end -- redispatch the same saved target
    end
    pending = {seq=generation, job=S.created, op=op, before=old, after=after,
        fuel=turtle.getFuelLevel(), depth=#S.tasks, kind=task().kind}
    publish(DIR .. "/action","action",pending)
    local fn = move and turtle[op] or (op == "right" and turtle.turnRight or turtle.turnLeft)
    local ok,why = fn()
    if ok then
        S.pos=after
        if move then task().moved=true; motionCount=motionCount+1 end
    end
    -- Even a failed call is committed before removing the intent. This
    -- makes the same recovery rule apply before and after a failed call.
    checkpoint()
    fs.delete(DIR .. "/action"); pending=nil
    if not ok and not move then fail("Turn failed: " .. tostring(why)) end
    return ok,why
end
local function face(h)
    local d=(h-S.pos.h)%4
    if d == 0 then return true end
    motion(d == 3 and "left" or "right")
    return false -- one motion per dispatcher step
end
local function faceSide(which)
    return which=="top" or face(sides[which])
end
local function physicalSide(which)
    return which=="top" and "top" or sideNames[(sides[which]-S.pos.h)%4]
end
local function direction(p)
    local c=S.pos
    if not adjacent(c,p) then fail("Route step is not adjacent") end
    if p.y ~= c.y then return p.y > c.y and "up" or "down" end
    for h=0,3 do
        if c.x+DX[h] == p.x and c.z+DZ[h] == p.z then return "forward",h end
    end
end

local function describe(p)
    local s=("%d,%d,%d heading %d"):format(p.x,p.y,p.z,p.h)
    if S.anchor then
        local w=world(p)
        local names={[0]="north","east","south","west"}
        s=s .. (" (world %d,%d,%d facing %s)"):format(w.x,w.y,w.z,names[(S.anchor.h+p.h)%4])
    end
    return s
end
local function actionRecord()
    local path=DIR .. "/action"
    if not fs.exists(path) then return end
    local j=readRecord(path,"action")
    if j.job~=S.created or not integer(j.seq,1,generation) or j.seq < generation-1
        or not ({forward=true,up=true,down=true,left=true,right=true})[j.op]
        or not validPoint(j.before,true) or not validPoint(j.after,true)
        or not integer(j.depth,1,16) or type(j.kind) ~= "string"
        or (j.fuel ~= "unlimited" and not integer(j.fuel,0,2^52)) then
        recovery("Invalid action journal; preserve " .. DIR)
    end
    local a=afterPose(j.op,j.before)
    local move=j.op~="left" and j.op~="right"
    if not same(a,j.after) or a.h ~= j.after.h or #S.tasks ~= j.depth or task().kind ~= j.kind
        or (move and j.kind ~= "walk" and j.kind ~= "mine" and j.kind ~= "floor") then recovery("Action and checkpoint disagree") end
    if move then
        local t=task()
        local dest=t.kind=="walk" and t.path[t.i]
            or t.kind=="floor" and point(0,t.path[#t.path].y-1,0) or t.p
        if not dest or not same(dest,j.after) or t.mode=="below" then recovery("Journal has the wrong motion target") end
    end
    local before = same(S.pos,j.before) and S.pos.h == j.before.h
    local after = same(S.pos,j.after) and S.pos.h == j.after.h
    if (j.seq == generation and not before) or (j.seq < generation and not before and not after)
        or (move and (task().moved == true) ~= (j.seq < generation and after)) then
        recovery("Action pose and checkpoint disagree")
    end
    return j
end
local function reconcile(manualSeq, manualChoice)
    -- Drain any old turtle command still queued after a stop (notably
    -- Ctrl+T while an API call was waiting for its result). Inspect is a
    -- read-only command on the same queue as moves, turns and transfers.
    turtle.inspectDown()
    local j=actionRecord()
    if not j or j.seq < generation then
        if manualSeq then recovery("No matching unresolved action") end
        if S.anchor then
            local fix=locate(2)
            if not fix or not same(fix,world(S.pos)) then
                recovery("GPS cannot verify the saved position: " .. describe(S.pos))
            end
        end
        if j then fs.delete(DIR .. "/action") end
        return
    end
    local move=j.op ~= "left" and j.op ~= "right"
    local choice
    if S.anchor then
        local fix=locate(2)
        if fix then
            if not same(fix,world(j.before)) and not same(fix,world(j.after)) then
                recovery("GPS disagrees with both journal positions; do not move the turtle")
            end
            if move then choice=same(fix,world(j.before)) and "before" or "after" end
        elseif not manualSeq then
            recovery("No GPS fix for pending " .. j.op .. "; restore GPS or verify the pose manually."
                .. "\nBefore: " .. describe(j.before) .. "\nAfter: " .. describe(j.after)
                .. "\nAfter verifying: chunk_dig resolve " .. j.seq .. " before|after")
        end
    elseif move and type(j.fuel) == "number" and type(turtle.getFuelLevel()) == "number" then
        -- CC:Tweaked moves and deducts fuel in the same server tick.
        -- Applies to ordinary chunk unload, not independent disk/world rollback.
        local delta=j.fuel-turtle.getFuelLevel()
        if delta == 0 then choice="before" elseif delta == 1 then choice="after" end
    end
    if manualSeq then
        if manualSeq ~= j.seq then recovery("Action generation changed; run chunk_dig status") end
        if S.anchor and choice and manualChoice ~= choice then recovery("Manual choice disagrees with GPS") end
        choice=manualChoice -- operator explicitly verified actual pose
    end
    if not choice then
        recovery("Unresolved " .. j.op .. "; verify the turtle in place."
            .. "\nBefore: " .. describe(j.before) .. "\nAfter: " .. describe(j.after)
            .. "\nAfter verifying: chunk_dig resolve " .. j.seq .. " before|after")
    end
    if choice == "after" then
        S.pos=j.after
        if move then task().moved=true end
    end
    checkpoint()
    fs.delete(DIR .. "/action")
end

-- Inventory changes replay by observation, not by a saved slot index/count.
local function emptySlot()
    for i=1,16 do if turtle.getItemCount(i) == 0 then return true end end
    return false
end
local function cargoSpace()
    if emptySlot() then return true end
    for j=16,2,-1 do
        local d=turtle.getItemDetail(j)
        if d then
            for i=1,j-1 do
                local a=turtle.getItemDetail(i)
                if a and a.name == d.name and turtle.getItemSpace(i)>0 then
                    turtle.select(j)
                    local ok=turtle.transferTo(i)
                    turtle.select(1)
                    if ok and turtle.getItemCount(j)==0 then return true end
                end
            end
        end
    end
    return emptySlot()
end
local learnedFuel = {}
-- True if turtle.refuel would accept the item in this slot (consumes nothing).
local function isFuel(slot)
    local d=turtle.getItemDetail(slot)
    if not d or FUEL_EXCLUDE[d.name] then return false end
    turtle.select(slot)
    local ok=turtle.refuel(0)
    turtle.select(1)
    return ok and true or false,d
end
local function burn(slot)
    turtle.select(slot)
    local d=turtle.getItemDetail(slot)
    local before=fuel()
    local ok=d and turtle.refuel(1)
    turtle.select(1)
    if ok and fuel()>before then
        S.lastFuel=d.name
        -- Learn values of fuels not in the table; only exact if not capped.
        if not fuelValues[d.name] and fuel()<limit() then learnedFuel[d.name]=fuel()-before end
        return true
    end
    return false
end
local function carried(need)
    if fuel() >= need then return end
    for i=1,16 do
        while fuel()<need and turtle.getItemCount(i)>0 and isFuel(i) and burn(i) do end
    end
end
local function carriedBlocks(need)
    for i=1,16 do
        while fuel()<need do
            local d=turtle.getItemDetail(i)
            if not d or d.name~=COAL_BLOCK or not burn(i) then break end
        end
    end
end
local function inventoryAt(which, generic)
    local side=physicalSide(which)
    if generic then return peripheral.hasType(side,"inventory") end
    local p=peripheral.wrap(side)
    return p and type(p.list)=="function" and p or nil
end
local function sideProbe(which)
    local side=physicalSide(which)
    local inspect=side=="front" and turtle.inspect or side=="top" and turtle.inspectUp
    local block="not inspected (requires front or top)"
    if inspect then
        local ok,detail=inspect()
        block=ok and detail.name or tostring(detail)
    end
    local types={peripheral.getType(side)}
    return ("home %s -> current %s at heading %d; block=%s; peripheral=%s; inventory=%s")
        :format(which,side,S.pos.h,block,#types>0 and table.concat(types,",") or "none",
            tostring(not not peripheral.hasType(side,"inventory")))
end
local function drop(which,i)
    local side=physicalSide(which)
    if side~="front" and side~="top" then fail("Output transfer attempted before facing storage") end
    turtle.select(i)
    local ok,why=(side=="top" and turtle.dropUp or turtle.drop)()
    turtle.select(1)
    if turtle.getItemCount(i)==0 then return true end
    if ok or tostring(why):lower():find("space") then return false,"output inventory full" end
    return false,"output transfer failed: " .. tostring(why)
end
local function canDig(p,name)
    if name == "minecraft:bedrock" or (name:match("^allthemodium:") and name:find("ore"))
        or name:find("chest") or name:find("barrel") or name:find("shulker") or name:find("drawer")
        then return false end
    if p.y == 0 then
        return same(p,HOME) and (name:find("sand") or name:find("gravel") or name:find("concrete_powder"))
    end
    return p.y < 0 and inBox(p.x,p.z)
end
local function waitFor(state,message)
    announce(state,message); sleep(S.retry)
end
local function guardedDig(dir,p)
    -- Never trust the earlier inspection: a turtle can arrive while the
    -- caller checks its cargo or retries a failed action.
    local present,b,waited=inspectTarget(dir)
    if waited or not present then return nil end
    if not canDig(p,b.name) then return false,"protected block: " .. b.name end
    return dirAPI("dig",dir)()
end
local function afterFailedMove(dir,label,why)
    local present,_,waited=inspectTarget(dir)
    if waited then return end
    if not present then dirAPI("attack",dir)() end
    waitFor("blocked",label .. " move failed: " .. tostring(why))
end
local function baseWait(t,stage,message)
    if t.stage~=stage then t.stage=stage; checkpoint() end
    waitFor(stage,message)
end

-- Shared output and fuel in one adjacent inventory, serviced directly with
-- drop/suck (dropUp/suckUp for top storage). No modem or wired network.
--
-- turtle.suck cannot choose a source slot or ask for coal; it takes items
-- in the storage's own extraction order. Intake is therefore a bounded
-- attempt: at most INTAKE_PULLS pulls of up to 64 items, each into an empty
-- turtle slot. Every received item is inspected; only INTAKE_FUEL is burned.
-- Rejected items stay in the turtle until the attempt ends, so the same
-- stack is not pulled straight back, then are returned (anything the
-- storage refuses is kept as cargo). A failed attempt waits
-- INTAKE_RETRY_SECONDS, or until the storage listing changes, before the
-- next one. The attempt is checkpointed with a snapshot of the turtle
-- inventory taken before the first pull, so after a reboot anything above
-- that snapshot is known to be unprocessed intake, never ordinary cargo.
local INTAKE_PULLS = 4
local INTAKE_RETRY_SECONDS = 60
local intakeHold -- {untilTime, listing, message}; in memory only

local function roomForFuel(t)
    local headroom=limit()-fuel()
    return headroom>=fuelValues[COAL_BLOCK] or (not t.final and fuel()<t.need and headroom>0)
end
-- Burn one item now only if its fuel fits, or it is needed for this trip.
-- Unknown values are learned from the first burn.
local function canBurn(t,name)
    if fuel()==math.huge or FUEL_EXCLUDE[name] then return false end
    local headroom=limit()-fuel()
    if headroom<=0 then return false end
    local v=fuelValues[name] or learnedFuel[name]
    local short=not t.final and fuel()<t.need
    if v then return headroom>=v or short end
    return short or headroom>=fuelValues[COAL_BLOCK]
end
local function bufferSlot()
    if not cargoSpace() then return end
    for i=1,16 do if turtle.getItemCount(i)==0 then return i end end
end

-- A full cargo inventory can still make room if the tank can take
-- an entire carried coal-block stack plus a block from the storage.
local function burnCarriedForBuffer()
    local max=math.floor((limit()-fuel())/fuelValues[COAL_BLOCK])-1
    if max<1 then return end
    local best,slot
    for i=1,16 do
        local d=turtle.getItemDetail(i)
        if d and d.name==COAL_BLOCK and d.count<=max and (not best or d.count<best) then
            best,slot=d.count,i
        end
    end
    if slot then
        for _=1,best do if not burn(slot) then return end end
        return slot
    end
end

local function inventorySnapshot()
    local s={}
    for i=1,16 do
        local d=turtle.getItemDetail(i)
        s[i]=d and {name=d.name,count=d.count} or false
    end
    return s
end
-- Items in slot i received by the current intake attempt.
local function intakeExtra(t,i)
    local d=turtle.getItemDetail(i)
    if not d then return nil,0 end
    local b=t.intake.base[i]
    if b and b.name==d.name then return d,math.max(0,d.count-b.count) end
    return d,d.count
end
-- Storage listing, only as a hint and change detector. It never selects
-- what suck returns.
local function storageListing(which)
    local ok,items=pcall(peripheral.call,physicalSide(which),"list")
    if not ok or type(items)~="table" then return nil end
    local keys,coal={},false
    for slot,d in pairs(items) do
        if type(d)=="table" and type(d.name)=="string" then
            keys[#keys+1]=tostring(slot) .. "=" .. d.name .. "x" .. tostring(d.count)
            if (fuelValues[d.name] or learnedFuel[d.name]) and not FUEL_EXCLUDE[d.name] then coal=true end
        end
    end
    table.sort(keys)
    return table.concat(keys,";"),coal
end
local function describeSeen(seen)
    local parts={}
    for name,n in pairs(seen or {}) do parts[#parts+1]=n .. " " .. name end
    table.sort(parts)
    return #parts>0 and table.concat(parts,", ") or "nothing"
end
local function startIntake(t,purpose)
    local into=bufferSlot() or burnCarriedForBuffer()
    if not into then return false,"all 16 turtle slots occupied; no temporary slot for fuel intake" end
    t.intake={stage="pull",purpose=purpose,pulls=0,base=inventorySnapshot(),seen={},refused={}}
    return true
end
local function finishIntake(t,result,why)
    t.intake.stage,t.intake.result,t.intake.why="done",result,why
    return true
end
local function intakeStep(t)
    local I=t.intake
    local top=physicalSide(S.output)=="top"
    if I.stage=="done" then return end
    -- Burn received fuel first, so it is never returned or unloaded unburned.
    -- Any item turtle.refuel accepts counts, unless listed in FUEL_EXCLUDE.
    for i=1,16 do
        while true do
            local d,n=intakeExtra(t,i)
            if n<=0 or not canBurn(t,d.name) or not isFuel(i) or not burn(i) then break end
        end
    end
    if I.stage=="pull" then
        if fuel()==math.huge or not roomForFuel(t) then I.stage="return"; I.result="fueled"; return true end
        if I.pulls>=INTAKE_PULLS then I.stage="return"; I.result="limit"; return true end
        local into
        for i=1,16 do if turtle.getItemCount(i)==0 then into=i; break end end
        if not into then I.stage="return"; I.result="no_slot"; return true end
        if not inventoryAt(S.output,true) then I.stage="return"; I.result="missing"; return true end
        -- Count the pull before making it: a reboot cannot exceed the bound.
        I.pulls=I.pulls+1
        checkpoint()
        local before=inventorySnapshot()
        turtle.select(into)
        local _,why=(top and turtle.suckUp or turtle.suck)(64)
        turtle.select(1)
        local got=0
        for i=1,16 do
            local d=turtle.getItemDetail(i)
            local b=before[i]
            local n=d and (d.count-((b and b.name==d.name) and b.count or 0)) or 0
            if n>0 then got=got+n; I.seen[d.name]=(I.seen[d.name] or 0)+n end
        end
        if got==0 then I.stage="return"; I.result="empty"; I.why=why and tostring(why) or nil end
        return true
    end
    -- Return stage: give back rejected items and unburned surplus fuel.
    for i=16,1,-1 do
        local _,n=intakeExtra(t,i)
        if n>0 and not I.refused[i] then
            if not inventoryAt(S.output,true) then I.refused[i]=true; return true end
            turtle.select(i)
            local before=turtle.getItemCount(i)
            local ok,why=(top and turtle.dropUp or turtle.drop)(n)
            turtle.select(1)
            if turtle.getItemCount(i)>=before then I.refused[i]=true end
            return true
        end
    end
    local kept=0
    for i=1,16 do local _,n=intakeExtra(t,i); kept=kept+n end
    I.kept=kept
    I.stage="done"
    return true
end
-- Explain a finished attempt that did not provide enough fuel.
local function intakeProblem(I,hasCoalListed)
    local seen="pulled " .. describeSeen(I.seen) .. " in " .. I.pulls .. " bounded pull(s)"
    local kept=(I.kept or 0)>0 and ("; " .. I.kept .. " rejected item(s) the storage would not take back are kept in the turtle") or ""
    if I.result=="no_slot" then return "no empty turtle slot for fuel intake; " .. seen .. kept end
    if I.result=="missing" then return "shared inventory disappeared during intake; " .. seen .. kept end
    if I.pulls<=1 and I.result=="empty" and not next(I.seen) then
        return "shared inventory gave no items (empty, or it does not allow extraction" .. (I.why and (": " .. I.why) or "") .. ")"
    end
    if hasCoalListed==false then
        return "shared inventory lists no recognised fuel; add coal blocks or other fuel; " .. seen .. kept
    end
    return "no burnable fuel reached by direct suck; " .. seen .. kept
        .. ". suck takes items in the storage's own extraction order and cannot select fuel,"
        .. " so other items ahead of it can block fuel the GUI shows; use a fuel-only inventory"
        .. " or a separate fuel side"
end

local function sharedBase(t)
    if t.sharedFuelSlot then
        -- From an older wired-dock checkpoint: finish that one coal block.
        local d=turtle.getItemDetail(t.sharedFuelSlot)
        if d then
            if d.name~=COAL_BLOCK or d.count~=1 then
                recovery("Unexpected item in shared fuel buffer slot " .. t.sharedFuelSlot
                    .. "; stop other access to the inventory and remove that item before resuming")
            end
            if fuel()<limit() and fuel()~=math.huge then
                if not burn(t.sharedFuelSlot) then
                    waitFor("waiting_fuel","could not burn coal block in slot " .. t.sharedFuelSlot)
                end
                return
            end
            -- If fuel settings changed while stopped, treat the block as
            -- ordinary cargo rather than discarding it or overfilling.
        end
        t.sharedFuelSlot=nil
        return true
    end
    if t.stage=="orient" then
        if face(0) then return pop() end
        return
    end
    if t.need>limit() then
        if face(0) then fail("round trip needs " .. t.need .. " fuel but the fuel limit is " .. limit()) end
        return
    end
    if not t.intake and not t.final then
        carriedBlocks(t.need)
        carried(t.need)
    end
    -- Horizontal storage is checked through the front, never through an
    -- upgrade side that can mask an adjacent peripheral. Top needs no turn.
    if not faceSide(S.output) then return end
    -- A block on its own does not establish a usable adjacent inventory.
    if not inventoryAt(S.output,true) then
        if t.intake and t.intake.stage~="done" then return intakeStep(t) end
        waitFor(t.intake and "waiting_fuel" or "waiting_output",
            "no adjacent item inventory capability; items retained: " .. sideProbe(S.output))
        return
    end
    if t.stage=="validate_output" or t.stage=="validate_fuel" or t.stage=="invalid_base" then
        t.stage,t.problem=t.intake and "refuel" or "unload",nil
        return true
    end
    -- An intake in progress always finishes before any unloading.
    if t.intake and t.intake.stage~="done" then return intakeStep(t) end
    local now=os.clock()
    if t.intake then
        local I=t.intake
        t.intake=nil
        if I.purpose=="fuel" and fuel()>=t.need then
            -- Enough for this trip even if the tank is not full: never
            -- start another pull-and-return cycle just to top up.
            intakeHold=nil
            t.stage="orient"
        elseif I.purpose=="fuel" then
            local listing,coal=storageListing(S.output)
            intakeHold={untilTime=now+INTAKE_RETRY_SECONDS,listing=listing,message=intakeProblem(I,coal)}
        elseif I.purpose=="cargo" and fuel()<limit() and roomForFuel(t) and I.result~="fueled" then
            local listing=storageListing(S.output)
            intakeHold={untilTime=now+INTAKE_RETRY_SECONDS,listing=listing,message=intakeProblem(I)}
        else
            intakeHold=nil
        end
        return true
    end
    local held=false
    if intakeHold then
        local listing=storageListing(S.output)
        if now<intakeHold.untilTime and (listing==nil or listing==intakeHold.listing) then held=true
        else intakeHold=nil end
    end
    local hasCargo,transferError
    for i=1,16 do
        local n=turtle.getItemCount(i)
        if n>0 then
            hasCargo=true
            local _,err=drop(S.output,i)
            if turtle.getItemCount(i)<n then return end
            transferError=err or "no cargo accepted"
        end
    end
    if hasCargo then
        -- Burning coal from a full storage can free space for cargo.
        if not held and fuel()~=math.huge and roomForFuel(t) then
            local ok,err=startIntake(t,"cargo")
            if ok then return true end
            transferError=transferError .. "; " .. err
        elseif held then transferError=transferError .. "; " .. intakeHold.message end
        baseWait(t,"waiting_output",transferError .. "; cargo retained")
        return
    end
    if t.final or fuel()==math.huge or not roomForFuel(t) then t.stage="orient"; return true end
    if t.stage~="refuel" and t.stage~="waiting_fuel" then t.stage="refuel"; return true end
    if not held then
        local ok,err=startIntake(t,"fuel")
        if ok then return true end
        intakeHold={untilTime=now+S.retry,message=err}
    end
    if fuel()>=t.need then intakeHold=nil; t.stage="orient"; return true end
    baseWait(t,"waiting_fuel",intakeHold and intakeHold.message or "waiting for fuel")
end

-- Cleared geometry is persisted as integer cell records, not Lua closures.
local function get(c,x,z) return c.cells[K(x,z)] or 0 end
local function cellInfo(c,x,z)
    local n=get(c,x,z)
    if n <= 0 then fail("Expected a cleared route cell") end
    local v=math.floor(n/2)
    return math.floor(v/(side*side+1)), v%(side*side+1), n%2 == 1
end
local function mark(c,d,r)
    local p=S.pos
    local present,b=turtle.inspectDown()
    -- A parked turtle isn't permanent terrain; keep the descent candidate.
    local candidate=not present or isTurtle(b) or canDig(target("down",p),b.name)
    setCell(c,p.x,p.z,2*(d*(side*side+1)+r)+(candidate and 1 or 0))
    c.count, S.total=c.count+1,S.total+1
end
local function block(c,x,z)
    if get(c,x,z)==0 then setCell(c,x,z,-1); c.nblocked=c.nblocked+1 end
end
local function bfs(c,fx,fz,tx,tz,unknown)
    local start,goal=K(fx,fz),K(tx,tz)
    local q,seen,i={start},{[start]=start},1
    while i<=#q do
        local k=q[i]; i=i+1
        if k==goal then
            local path={}
            while true do
                local x,z=xz(k)
                path[#path+1]=point(x,c.y,z)
                if k==start then break end
                k=seen[k]
            end
            for a=1,math.floor(#path/2) do
                local b=#path-a+1; path[a],path[b]=path[b],path[a]
            end
            return path
        end
        local x,z=xz(k)
        for h=0,3 do
            local nx,nz=x+DX[h],z+DZ[h]
            if inBox(nx,nz) then
                local nextK,v=K(nx,nz),get(c,nx,nz)
                if not seen[nextK] and (v>0 or (unknown and v==0)) then
                    seen[nextK]=k; q[#q+1]=nextK
                end
            end
        end
    end
    return nil,seen
end
local function append(out,more,first)
    for i=first or 1,#more do out[#out+1]=more[i] end
    return out
end
local function reversed(path)
    local out={}
    for i=#path,1,-1 do out[#out+1]=path[i] end
    return out
end
local function routeFrom(c,x,z)
    local _,r=cellInfo(c,x,z)
    local region=c.regions[r]
    local path=bfs(c,x,z,region.entry.x,region.entry.z)
    if not path then fail("No cleared route to region entry") end
    return append(path,region.up)
end
-- During a find-floor search there is no mined layer yet. The only route
-- home is the recorded descent column, back up to the original home.
local function floorTask()
    for i=#S.tasks,1,-1 do if S.tasks[i].kind=="floor" then return S.tasks[i] end end
end
local function descentHome()
    local f=floorTask()
    if not f or not same(f.path[#f.path],S.pos) then fail("No recorded route home from the find-floor search") end
    return reversed(f.path)
end
local function routeHome()
    local p=S.pos
    if p.y==0 then return {HOME} end
    if not S.cur then return descentHome() end
    return routeFrom(S.cur,p.x,p.z)
end
local function homeCost()
    local p=S.pos
    if p.y==0 then return 0 end
    if not S.cur then return #descentHome()-1 end
    local d,r=cellInfo(S.cur,p.x,p.z)
    return d+#S.cur.regions[r].up
end
local function crossRoute(x,z)
    local p,c=S.pos,S.cur
    local _,r=cellInfo(c,p.x,p.z)
    local entry=c.regions[r].entry
    local a=bfs(c,p.x,p.z,entry.x,entry.z)
    local b=bfs(S.par,entry.x,entry.z,x,z)
    return a and b and append(a,b)
end
local function onArrive()
    local c,p=S.cur,S.pos
    if get(c,p.x,p.z)>0 then return end
    local best,r
    for h=0,3 do
        local x,z=p.x+DX[h],p.z+DZ[h]
        if inBox(x,z) and get(c,x,z)>0 then
            local d,region=cellInfo(c,x,z)
            if not best or d<best then best,r=d,region end
        end
    end
    if not best then fail("No cleared neighbour") end
    mark(c,best+1,r)
end
local function addRegion(up)
    local c,p=S.cur,S.pos
    local r=#c.regions+1
    c.regions[r]={entry=point(p.x,p.y,p.z),up=up}
    mark(c,0,r)
end
local function newLayer(up)
    S.layer=S.layer+1
    S.par=S.cur
    S.cur={y=-S.layer,cells={},regions={},count=0,nblocked=0,skipped=0}
    addRegion(up)
end
local function cellAt(i)
    local z=math.floor((i-1)/side)
    local col=(i-1)%side
    return z%2==0 and col or side-1-col,z
end

-- Each dispatch is either a logical transition (checkpoint on return), a
-- single journaled motion (checkpoint inside motion), or a retryable world
-- operation. No Lua call stack, loop index or stale transfer count is saved.
local function service(kind,why,extra)
    for _,t in ipairs(S.tasks) do if t.kind=="service" then fail("Recursive service trip") end end
    local path=routeHome()
    local h=math.max(#path-1,homeCost())
    return push("service",{stage="out",path=path,saved=S.pos,reason=why,
        transit=kind=="cargo" and "returning_to_unload" or "returning_to_refuel",
        need=math.max(2*h+2*S.progress+S.margin,h+(extra or 0))})
end
local function budget(need)
    reserve=need
    if fuel()>=need then return false end
    carried(math.min(limit(),need+S.progress))
    if fuel()>=need then return false end
    return service("fuel","fuel " .. fuel() .. " below reserve " .. need,need)
end
local function room()
    if cargoSpace() then return false end
    return service("cargo","no empty cargo slot")
end
local function pushWalk(path)
    return push("walk",{path=path,i=2})
end
local function pushMine(p, mode)
    return push("mine",{p=p,mode=mode})
end

handlers.walk = function(t)
    if t.moved then t.i=t.i+1; t.moved=nil; return true end
    local p=t.path[t.i]
    if not p then return pop() end
    if fuel()<#t.path-t.i+1 then fail("Insufficient fuel for remaining recorded travel; refuel in place before resuming") end
    local dir,h=direction(p)
    if h and not face(h) then return end
    local present,b,waited=inspectTarget(dir)
    if waited then return end
    if present then
        if canDig(p,b.name) and cargoSpace() then
            local ok,why=guardedDig(dir,p)
            if ok==false then waitFor("blocked","Route dig failed: " .. tostring(why)) end
        else waitFor("blocked","Route obstructed by " .. b.name .. " at " .. p.x .. "," .. p.y .. "," .. p.z) end
        return
    end
    local ok,why=motion(dir)
    if ok==false then afterFailedMove(dir,"Route",why) end
end
handlers.mine = function(t)
    if t.moved then return pop(true) end
    -- Crossings pre-budget both the excursion and the safe return.
    local isolated = t.mode=="isolated"
    if not isolated and budget(homeCost()+2+S.margin) then return true end
    local dir,h=direction(t.p)
    if h and not face(h) then return end
    local present,b,waited=inspectTarget(dir)
    if waited then return end
    if present then
        if not canDig(t.p,b.name) then return pop(false) end
        if isolated then
            if not cargoSpace() then return pop(nil) end
        elseif room() then return true end
        local ok=guardedDig(dir,t.p)
        if ok==false then
            local still,_,paused=inspectTarget(dir)
            if paused then return end
            if t.mode=="below" or still then return pop(false) end
        end
        -- Reinspect on the next dispatch, including after a successful dig
        -- or reboot. This also handles another gravity block falling in.
        return
    end
    if t.mode=="below" then return pop(true) end
    local ok,why=motion(dir)
    if ok==false then afterFailedMove(dir,"Mining",why) end
end

handlers.base = function(t)
    if not same(S.pos,HOME) then fail("Base operation outside home") end
    if S.output==S.fuel then return sharedBase(t) end
    if t.stage=="invalid_base" then
        if not face(0) then return end
        local why=t.problem
        t.stage,t.problem="validate_output",nil
        checkpoint()
        fail(why)
    end
    if t.stage=="validate_output" or t.stage=="validate_fuel" then
        local output=t.stage=="validate_output"
        local which=output and S.output or S.fuel
        if not faceSide(which) then return end
        if not inventoryAt(which) then
            t.stage="invalid_base"
            t.problem="no " .. (output and "output" or "fuel") .. " inventory on " .. which .. " side of home; " .. sideProbe(which)
            return true
        end
        t.stage=output and "validate_fuel" or "unload"
        return true
    end
    if t.stage=="orient" then
        if face(0) then return pop() end
        return
    end
    if t.stage=="unload" or t.stage=="waiting_output" then
        if not t.final then carried(t.need) end
        local slot
        for i=1,16 do if turtle.getItemCount(i)>0 then slot=i; break end end
        if slot then
            if not faceSide(S.output) then return end
            local ok,why
            if inventoryAt(S.output) then ok,why=drop(S.output,slot)
            else why="output inventory missing; " .. sideProbe(S.output) end
            if not ok then
                baseWait(t,"waiting_output",why)
            end
            return
        end
        t.stage=(t.final or fuel()==math.huge) and "orient" or "refuel"
        return true
    end
    if t.need>limit() then
        if face(0) then fail("round trip needs " .. t.need .. " fuel but the fuel limit is " .. limit()) end
        return
    end
    if turtle.getItemCount(1)>0 then
        local d=turtle.getItemDetail(1)
        if d.name=="minecraft:coal_block" and fuel()<limit() and burn(1) then return end
        -- Keep wrong/leftover items, even if the output fills during refuel.
        if not faceSide(S.output) then return end
        local ok,why
        if inventoryAt(S.output) then ok,why=drop(S.output,1)
        else why="output inventory missing; " .. sideProbe(S.output) end
        if not ok then waitFor("waiting_output",why)
        elseif d.name~="minecraft:coal_block" then
            baseWait(t,"waiting_fuel","Fuel inventory must contain only coal blocks")
        end
        return
    end
    if fuel()>=limit() or (fuel()>=t.need and limit()-fuel()<fuelValues["minecraft:coal_block"]) then
        t.stage="orient"; return true
    end
    if not faceSide(S.fuel) then return end
    local sourceInventory=inventoryAt(S.fuel)
    if not sourceInventory then
        if fuel()>=t.need then t.stage="orient"; return true end
        baseWait(t,"waiting_fuel","fuel inventory missing; " .. sideProbe(S.fuel))
        return
    end
    turtle.select(1)
    local list=sourceInventory.list()
    local source=next(list)
    local ok,why=(S.fuel=="top" and turtle.suckUp or turtle.suck)(1)
    turtle.select(1)
    if ok and turtle.getItemCount(1)>0 then
        if t.stage=="waiting_fuel" then t.stage="refuel"; return true end
        return
    end
    if fuel()>=t.need then t.stage="orient"; return true end
    baseWait(t,"waiting_fuel",source and ("fuel transfer failed: " .. tostring(why)) or "fuel inventory empty")
end

handlers.service = function(t)
    if t.stage=="out" then t.stage="at_base"; return pushWalk(t.path) end
    if t.stage=="at_base" then t.stage="back"; return push("base",{stage="unload",need=t.need}) end
    if t.stage=="back" then
        if fuel()<t.need then return push("base",{stage="unload",need=t.need}) end
        t.stage="restore"; return pushWalk(reversed(t.path))
    end
    if not same(S.pos,t.saved) then fail("Did not return to saved work cell") end
    if not face(t.saved.h) then return end
    S.trips=S.trips+1
    pop()
    return true
end

handlers.sweep = function(t)
    local c,p=S.cur,S.pos
    if t.target then
        if result() then onArrive() else block(c,t.target.x,t.target.z) end
        t.target=nil
        return true
    end
    local i=t.i
    -- Scan in memory. Publish the cursor independently before any physical
    -- operation, but do not write a checkpoint for each already-known cell.
    while i<=side*side do
        local x,z=cellAt(i)
        if get(c,x,z)==0 and not t.unreached[K(x,z)] then
            local path,seen
            if math.abs(p.x-x)+math.abs(p.z-z)==1 then path={p,point(x,p.y,z)}
            else path,seen=bfs(c,p.x,p.z,x,z,true) end
            if path then
                t.i=i; t.target=path[2]
                return pushMine(t.target,"normal")
            end
            for j=i,side*side do
                local a,b=cellAt(j); local k=K(a,b)
                if get(c,a,b)==0 and not seen[k] then t.unreached[k]=true end
            end
        end
        i=i+1
    end
    return pop()
end
handlers.isolated = function(t)
    if t.stage=="plan" then
        local path=crossRoute(t.x,t.z)
        if not path then return pop(false) end
        if room() then return true end
        local up=routeFrom(S.par,t.x,t.z)
        if budget(math.max(2*(#path-1)+homeCost(),#path+#up+2)+S.margin) then return true end
        t.stage,t.path,t.up="down",path,up
        return pushWalk(path)
    end
    if t.stage=="down" then
        t.stage="land"
        return pushMine(point(t.x,S.cur.y,t.z),"isolated")
    end
    if t.stage=="land" then
        local r=result()
        if r then addRegion(t.up); return pop(true) end
        t.stage=r==nil and "retry" or "blocked"
        return pushWalk(reversed(t.path))
    end
    if t.stage=="retry" then t.stage="plan"; return true end
    block(S.cur,t.x,t.z)
    return pop(false)
end
handlers.layer = function(t)
    if t.stage=="sweep" then
        t.stage="find"
        return push("sweep",{i=1,unreached={}})
    end
    if t.stage=="island" then
        if result() then t.stage,t.i="sweep",1 else t.stage="find" end
        return true
    end
    if S.par then
        for i=t.i,side*side do
            local x,z=cellAt(i)
            if get(S.cur,x,z)==0 and get(S.par,x,z)>0 then
                t.stage,t.i="island",i+1
                return push("isolated",{stage="plan",x=x,z=z})
            end
        end
    end
    local c=S.cur
    c.skipped=side*side-c.count-c.nblocked
    if c.skipped>0 then print("Layer " .. S.layer .. ": " .. c.skipped .. " cells not yet reachable") end
    return pop()
end
handlers.gotoCell = function(t)
    local p=S.pos
    if p.x==t.x and p.z==t.z then return pop() end
    local _,a=cellInfo(S.cur,p.x,p.z)
    local d,b=cellInfo(S.cur,t.x,t.z)
    local path
    if a~=b then
        local r=S.cur.regions[b]
        path=crossRoute(r.entry.x,r.entry.z)
        if not path then fail("No cleared route between regions") end
        path[#path+1]=r.entry
        local tail=bfs(S.cur,r.entry.x,r.entry.z,t.x,t.z)
        if not tail then fail("No cleared route inside target region") end
        append(path,tail,2)
    else
        path=bfs(S.cur,p.x,p.z,t.x,t.z)
        if not path then fail("No cleared route within layer") end
    end
    if budget(#path-1+d+#S.cur.regions[b].up+2+S.margin) then return true end
    return pushWalk(path)
end
handlers.below = function(t)
    if not S.par then return pop() end
    if t.stage=="dig" then
        t.stage="done_cell"
        return pushMine(point(t.x,S.par.y,t.z),"below")
    end
    if t.stage=="done_cell" then
        if result() then setCell(S.par,t.x,t.z,-2); S.total=S.total+1 end
        t.stage="find"
    end
    for i=t.i,side*side do
        local x,z=cellAt(i)
        if get(S.par,x,z)==0 and get(S.cur,x,z)>0 then
            t.i,t.x,t.z,t.stage=i+1,x,z,"dig"
            return push("gotoCell",{x=x,z=z})
        end
    end
    return pop()
end
handlers.descend = function(t)
    local c=S.cur
    if t.stage=="dig" then
        t.up=routeFrom(c,t.x,t.z); t.stage="land"
        return pushMine(point(t.x,c.y-1,t.z),"normal")
    end
    if t.stage=="land" then
        if result() then newLayer(t.up); return pop(true) end
        setCell(c,t.x,t.z,get(c,t.x,t.z)-1)
        t.stage="find"; t.up=nil
    end
    local best,k
    for key,v in pairs(c.cells) do
        if v>0 and v%2==1 then
            local d,r=cellInfo(c,xz(key)); local cost=d+#c.regions[r].up
            if not best or cost<best or (cost==best and key<k) then best,k=cost,key end
        end
    end
    if not k then return pop(false) end
    t.x,t.z=xz(k); t.stage="dig"
    return push("gotoCell",{x=t.x,z=t.z})
end
-- Find-floor search. Each dispatch inspects below once and makes at most one
-- journaled move. Only confirmed air ("No block to inspect") is entered.
-- Liquids, protected blocks and uncertain results pause in place; a failed
-- move is retried and is never taken as terrain or as quarry completion.
local floorPause
local function isLiquid(b)
    local n=b.name
    if n:find("water") or n:find("lava") or n:find("fluid") or n:find("liquid") then return true end
    if type(b.state)=="table" and (b.state.level~=nil or b.state.waterlogged==true) then return true end
    if type(b.tags)=="table" then
        for tag in pairs(b.tags) do
            local s=tostring(tag)
            if s:find("water") or s:find("lava") or s:find("fluid") then return true end
        end
    end
    return false
end
local function pauseFloor(why)
    floorPause=why
    announce("find_floor_paused",why)
    sleep(S.retry)
end
handlers.floor = function(t)
    if t.stage=="stopped" then
        if not same(S.pos,HOME) then fail("Find-floor stop outside home") end
        if not face(0) then return end
        fail(("find-floor reached its %d-block search limit without finding a diggable block."
            .. " The turtle is back at home and nothing was mined. Run chunk_dig archive to discard this job")
            :format(S.findFloor.maxDepth))
    end
    local here=t.path[#t.path]
    local depth=#t.path-1
    if t.stage=="land" then
        if result() then
            -- Start the normal quarry at the floor block's level. The layer's
            -- route home is the recorded descent column.
            S.layer,S.firstLayer=depth,depth+1
            newLayer(reversed(t.path)) -- S.layer becomes depth+1
            floorPause=nil
            return pop(true)
        end
        t.stage="search"
        checkpoint()
        pauseFloor("could not dig the block below at depth " .. depth .. "; rechecking")
        return
    end
    if t.moved then
        -- New table: saved routes are encoded once per table identity.
        local path={}
        for i,p in ipairs(t.path) do path[i]=p end
        path[#path+1]=point(0,here.y-1,0)
        t.path,t.moved=path,nil
        return true
    end
    if not same(S.pos,here) then fail("Find-floor position disagrees with the saved descent route") end
    local ok,present,b,waited=pcall(inspectTarget,"down")
    if not ok then
        if tostring(present):find("Terminated") then error(present,0) end
        return pauseFloor("cannot inspect below at depth " .. depth .. ": " .. tostring(present))
    end
    if waited then floorPause=nil; return end
    local below=point(0,here.y-1,0)
    if present then
        if type(b)~="table" or type(b.name)~="string" then
            return pauseFloor("uncertain inspection result below at depth " .. depth)
        end
        if isLiquid(b) then
            return pauseFloor("liquid below at depth " .. depth .. ": " .. b.name .. "; not treated as the floor")
        end
        if not canDig(below,b.name) then
            return pauseFloor("protected block below at depth " .. depth .. ": " .. b.name .. "; not treated as the floor")
        end
        floorPause=nil
        t.stage="land"
        return pushMine(below,"normal")
    end
    if b~="No block to inspect" then
        return pauseFloor("uncertain inspection result below at depth " .. depth .. ": " .. tostring(b))
    end
    floorPause=nil
    if depth>=S.findFloor.maxDepth then
        print("find-floor: still air below at the " .. S.findFloor.maxDepth .. "-block limit; returning home")
        t.stage="stopped"
        return pushWalk(reversed(t.path))
    end
    -- Fuel for this step plus the whole climb back, and the usual margin.
    if budget(depth+2+S.margin) then return true end
    local moved,why=motion("down")
    if moved==false then afterFailedMove("down","Find-floor descent",why) end
end

handlers.job = function(t)
    if t.stage=="start" then
        t.stage="first"
        return push("base",{stage="validate_output",need=2*S.progress+S.margin})
    elseif t.stage=="first" then
        if S.findFloor then
            t.stage="found"
            return push("floor",{stage="search",path={HOME}})
        end
        t.stage="first_land"
        return pushMine(point(0,-1,0),"normal")
    elseif t.stage=="found" then
        if not result() then fail("Find-floor search ended without a starting layer") end
        t.stage="layer"
        return true
    elseif t.stage=="first_land" then
        if not result() then fail("Cannot dig below home") end
        newLayer({HOME}); t.stage="layer"
        return true
    elseif t.stage=="layer" then
        t.stage="below"
        return push("layer",{stage="sweep",i=1})
    elseif t.stage=="below" then
        t.stage="descend"
        return push("below",{stage="find",i=1})
    elseif t.stage=="descend" then
        t.stage="next"
        return push("descend",{stage="find"})
    elseif t.stage=="next" then
        if result() then t.stage="layer"; return true end
        t.stage="final"
        return pushWalk(routeHome())
    elseif t.stage=="final" then
        t.stage="done"
        return push("base",{stage="unload",final=true,need=0})
    end
    if not same(S.pos,HOME) or S.pos.h~=0 then fail("Completion outside original home pose") end
    pop()
    S.done=true
    return true
end

local function validIntake(I)
    if type(I)~="table" or not ({pull=true,["return"]=true,done=true})[I.stage]
        or (I.purpose~="fuel" and I.purpose~="cargo") or not integer(I.pulls,0,INTAKE_PULLS)
        or type(I.base)~="table" or type(I.seen)~="table" or type(I.refused)~="table"
        or (I.result~=nil and type(I.result)~="string") or (I.why~=nil and type(I.why)~="string")
        or (I.kept~=nil and not integer(I.kept,0,16*64)) then return false end
    for i=1,16 do
        local b=I.base[i]
        if b~=false and (type(b)~="table" or type(b.name)~="string" or not integer(b.count,1,64)) then return false end
    end
    for k,v in pairs(I.seen) do if type(k)~="string" or not integer(v,1,2^31) then return false end end
    for k,v in pairs(I.refused) do if not integer(k,1,16) or v~=true then return false end end
    return true
end
local stages={
    job={start=true,first=true,first_land=true,found=true,layer=true,below=true,descend=true,next=true,final=true,done=true},
    floor={search=true,land=true,stopped=true},
    base={validate_output=true,validate_fuel=true,invalid_base=true,unload=true,waiting_output=true,refuel=true,waiting_fuel=true,orient=true},
    service={out=true,at_base=true,back=true,restore=true},
    layer={sweep=true,find=true,island=true}, isolated={plan=true,down=true,land=true,retry=true,blocked=true},
    below={find=true,dig=true,done_cell=true}, descend={find=true,dig=true,land=true},
}
validTask=function(t,i)
    if type(t)~="table" or not handlers[t.kind] or (t.kind=="job")~=(i==1)
        or (stages[t.kind] and not stages[t.kind][t.stage])
        or (t.moved~=nil and (t.moved~=true or (t.kind~="walk" and t.kind~="mine" and t.kind~="floor")))
        or (t.sharedFuelSlot~=nil and (t.kind~="base" or not integer(t.sharedFuelSlot,1,16)))
        or (t.intake~=nil and (t.kind~="base" or not validIntake(t.intake))) then return false end
    local k=t.kind
    if k=="walk" then return verifyRoute(t.path) and integer(t.i,2,#t.path+1) end
    if k=="floor" then
        -- The descent route is the starting column, from home downward.
        if not verifyRoute(t.path) then return false end
        for j,p in ipairs(t.path) do
            if p.x~=0 or p.z~=0 or p.y~=1-j then return false end
        end
        return true
    end
    if k=="mine" then return validPoint(t.p) and ({normal=true,isolated=true,below=true})[t.mode] end
    if k=="service" then return verifyRoute(t.path) and validPoint(t.saved,true)
        and same(t.path[1],t.saved) and same(t.path[#t.path],HOME) and type(t.reason)=="string"
        and (t.transit=="returning_to_unload" or t.transit=="returning_to_refuel")
        and integer(t.need,0,2^52) end
    if k=="base" then return integer(t.need,0,2^52) and (t.final==nil or t.final==true)
        and (t.stage~="invalid_base" or type(t.problem)=="string") end
    if k=="sweep" then return integer(t.i,1,side*side) and type(t.unreached)=="table"
        and (not t.target or validPoint(t.target)) end
    if k=="layer" then return integer(t.i,1,side*side+1) end
    if k=="below" and not integer(t.i,1,side*side+1) then return false end
    if k=="gotoCell" or k=="isolated" or ((k=="descend" or k=="below") and t.stage~="find") then
        if not integer(t.x,0,side-1) or not integer(t.z,0,side-1) then return false end
    end
    if k=="isolated" and t.stage~="plan" then return verifyRoute(t.path) and verifyRoute(t.up) end
    if k=="descend" and t.stage=="land" then return verifyRoute(t.up) end
    return true
end

local function reportPhase()
    local t=task()
    if t.kind=="base" then
        reserve=0
        if t.stage=="waiting_output" or t.stage=="waiting_fuel" then
            if status~=t.stage then announce(t.stage,"Retrying saved base operation") end
        elseif t.stage=="unload" then announce("unloading")
        elseif t.stage=="refuel" then announce("refueling","need " .. t.need)
        end
        return
    end
    for i=#S.tasks,1,-1 do
        local s=S.tasks[i]
        if s.kind=="service" then
            if t.kind=="walk" then
                local steps=t.i-2+(t.moved and 1 or 0)
                reserve=(s.stage=="restore" and steps or #t.path-1-steps)+S.margin
            end
            if s.stage=="at_base" or s.stage=="out" then announce(s.transit,s.reason)
            else announce("resuming","back to " .. describe(s.saved)) end
            return
        end
    end
    local f=S.layer==0 and floorTask()
    if f then
        if f.stage=="stopped" then
            if t.kind=="walk" then reserve=#t.path-t.i+1-(t.moved and 1 or 0)+S.margin end
            announce("returning_home","find-floor search limit reached")
        elseif not floorPause then
            reserve=#f.path+S.margin
            announce("finding_start_depth",("depth %d of max %d"):format(#f.path-1,S.findFloor.maxDepth))
        end
        return
    end
    if S.tasks[1].stage=="final" then
        if t.kind=="walk" then reserve=#t.path-t.i+1-(t.moved and 1 or 0)+S.margin end
        announce("returning_home","finished at layer " .. S.layer)
    elseif S.layer>0 then announce("mining","layer " .. S.layer)
    else announce("starting","Preparing first layer") end
end

local FIND_FLOOR_WARNING={
    "--find-floor: the turtle drops down its starting column through air and starts the",
    "normal quarry at the first diggable block it finds, at most %d blocks below home.",
    "WARNING: only the starting column is checked. This cannot prove the whole footprint",
    "is empty. Blocks elsewhere in the footprint above that level are skipped and never mined.",
}
local function confirmFindFloor()
    for _,line in ipairs(FIND_FLOOR_WARNING) do print(line:format(MAX_FIND_DEPTH)) end
    write("Type yes to continue: ")
    local answer=read()
    if type(answer)~="string" or answer:lower()~="yes" then
        fail("--find-floor not confirmed; no job was created or archived")
    end
end

local function run()
    -- Options are removed before positional parsing. They are validated
    -- before any saved state is read, archived or created.
    local findFloor=false
    do
        local kept={}
        for i=1,#args do
            local a=args[i]
            if a=="--find-floor" then
                if findFloor then fail("--find-floor was given more than once") end
                findFloor=true
            elseif type(a)=="string" and a:sub(1,2)=="--" then
                fail("Unknown option " .. a .. "; run chunk_dig for usage")
            else kept[#kept+1]=a end
        end
        for i=#args,1,-1 do args[i]=nil end
        for i,a in ipairs(kept) do args[i]=a end
    end
    local mode=args[1]
    if findFloor and (not mode or ({archive=true,status=true,resume=true,auto=true,
        resolve=true,["migrate-shared"]=true})[mode]) then
        fail("--find-floor only applies when starting a new job: chunk_dig <chunks> ... --find-floor or chunk_dig new <chunks> ... --find-floor")
    end
    if not mode then
        print("Usage: chunk_dig <chunks> [job name] [north|east|south|west] [--find-floor]")
        print("       chunk_dig new <chunks> [job name] [north|east|south|west] [--find-floor]")
        print("       chunk_dig archive")
        print("       chunk_dig resume | status | resolve <generation> <before|after> | migrate-shared")
        return
    end
    if mode=="archive" then
        if #args~=1 then fail("Usage: chunk_dig archive") end
        if not archiveState() then print("No saved quarry job to archive.") end
        return
    end
    local replacing=mode=="new"
    if replacing then
        if #args<2 or #args>4 then
            fail("Usage: chunk_dig new <chunks> [job name] [north|east|south|west] [--find-floor]")
        end
    else
        local loaded,r=pcall(readState)
        if not loaded then
            r=tostring(r)
            if r:sub(1,10)=="RECOVERY: " then fail(r) end
            recovery("Cannot validate saved state: " .. r)
        end
        if r then S,generation,side=r.job,r.seq,r.job.chunks*16 end
    end
    if mode=="status" then
        if not S then print("No saved quarry job"); return end
        if not S.done then turtle.inspectDown() end
        print(("%s | generation %d | %s\nHome: %s\nSaved: %s"):format(S.name,generation,
            S.done and "completed" or table.concat((function()
                local names={}; for _,t in ipairs(S.tasks) do names[#names+1]=t.kind .. "/" .. (t.stage or "-") end
                return names
            end)()," > "),describe(S.home),describe(S.pos)))
        print("Base: output=" .. S.output .. ", fuel=" .. S.fuel)
        if S.findFloor then
            local f
            for _,t in ipairs(S.tasks) do if t.kind=="floor" then f=t end end
            print(("Find floor: max depth %d; %s"):format(S.findFloor.maxDepth,
                S.firstLayer and ("mining started at layer " .. S.firstLayer)
                or f and ("searching at depth " .. (#f.path-1) .. " (" .. f.stage .. ")")
                or "search not started"))
        end
        local j=actionRecord()
        if j and j.seq==generation then
            print(("Pending %s #%d\nBefore: %s\nAfter: %s"):format(j.op,j.seq,describe(j.before),describe(j.after)))
        elseif same(S.pos,HOME) then
            print("Output check (using saved heading): " .. sideProbe(S.output))
            if S.output==S.fuel then
                print("Shared output and fuel: direct drop/suck on the same inventory; no modem needed")
            else
                print("Fuel check (using saved heading): " .. sideProbe(S.fuel))
            end
        end
        return
    end
    if mode=="migrate-shared" then
        if not S or S.done then fail("Migration requires an active saved job") end
        if S.output~="back" or S.fuel~="top" then
            fail("Migration only changes a saved output=back, fuel=top job; run chunk_dig status")
        end
        if not same(S.pos,HOME) then
            fail("Migration requires a saved stop at original home; use the old setup until the turtle reaches base")
        end
        local j=actionRecord()
        if j and j.seq==generation then recovery("Resolve the pending action before migrating; run chunk_dig status") end
        reconcile() -- drain queued commands and verify GPS if configured; no motion
        verifiedPose=true
        if not inventoryAt("back",true) then
            fail("Migration not saved: no adjacent item inventory capability; " .. sideProbe("back"))
        end
        S.fuel,S.sharedMigration="back",generation
        checkpoint()
        print("Saved shared back/back configuration; run chunk_dig resume")
        return
    end
    if mode=="auto" or mode=="resume" or mode=="resolve" then
        if not S or S.done then
            if mode~="auto" then print(S and "Saved job is completed" or "No active quarry checkpoint") end
            return
        end
        turtle.select(1)
        local seq,choice
        if mode=="resolve" then
            seq,choice=tonumber(args[2]),args[3]
            if not integer(seq,1,2^52) or (choice~="before" and choice~="after") then
                fail("Usage: chunk_dig resolve <generation> <before|after>")
            end
        end
        announce("recovering","Validating generation " .. generation)
        reconcile(seq,choice)
        verifiedPose=true
        announce("resumed","Continuing saved " .. task().kind .. " step")
    else
        local first=replacing and 2 or 1
        local chunks,name,facing=tonumber(args[first]),args[first+1],args[first+2]
        if not integer(chunks,1,64) or (facing and cardinal[facing]==nil) then fail("Invalid quarry size or cardinal facing; run chunk_dig for usage") end
        if S then fail("A saved quarry exists; use resume, or archive " .. DIR .. " before starting a new job") end
        if not sides[OUTPUT_SIDE] or not sides[FUEL_SIDE] then fail("Invalid output or fuel side") end
        local anchor
        if facing then
            anchor=locate(2)
            if not anchor then fail("GPS home fix unavailable; no job created") end
            anchor.h=cardinal[facing]
        end
        name=name or os.getComputerLabel() or ("Quarry " .. os.getComputerID())
        if #name>200 then fail("Job name is too long") end
        if replacing then
            local need,capacity=2*MIN_PROGRESS+SAFETY_MARGIN,limit()
            if need>capacity then fail("round trip needs " .. need .. " fuel but the fuel limit is " .. capacity) end
        end
        if findFloor then confirmFindFloor() end
        if replacing then
            -- Base checks that require turning remain in the journaled startup.
            archiveState()
        end
        turtle.select(1)
        S={owner=os.getComputerID(),created=os.epoch("utc"),chunks=chunks,name=name,output=OUTPUT_SIDE,fuel=FUEL_SIDE,
            margin=SAFETY_MARGIN,progress=MIN_PROGRESS,retry=RETRY_SECONDS,anchor=anchor,
            findFloor=findFloor and {maxDepth=MAX_FIND_DEPTH} or nil,
            home=HOME,pos=HOME,layer=0,total=0,trips=0,done=false,lastFuel="none consumed yet",
            tasks={{kind="job",stage="start"}}}
        side,generation,verifiedPose=chunks*16,0,true
        fs.makeDir(DIR)
        checkpoint()
        announce("starting",side .. "x" .. side .. ", output " .. S.output .. ", fuel " .. S.fuel
            .. (S.findFloor and (", find-floor max depth " .. S.findFloor.maxDepth) or ""))
    end
    while not S.done do
        reportPhase()
        local t=task()
        if handlers[t.kind](t) then checkpoint() end
        telemetry()
    end
    reserve=0
    announce("complete",S.total .. " cells, " .. S.layer .. " layers, " .. S.trips .. " service trips")
    while true do sleep(3); telemetry(true) end
end

local ok,why=pcall(run)
if not ok then
    why=tostring(why)
    if args[1]=="archive" or (args[1]=="new" and not S) then
        print("error: " .. why)
    else
        turtle.select(1)
        if pending then verifiedPose=false end
        local needRecovery=why:sub(1,10)=="RECOVERY: " or pending~=nil
        local state=needRecovery and "recovery_required" or (why=="Terminated" and "stopped" or "error")
        announce(state,why)
    end
end
