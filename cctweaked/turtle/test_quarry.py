"""Offline simulation tests for chunk_dig.lua and turtle_wireless_dash.lua.

Requires the Python package `lupa`. Not used in-game.

The harness simulates a small world in the turtle's own frame
(x = forward, y = up, z = right), mock turtle/peripheral/rednet/gps APIs,
stationary output and fuel inventories next to home, and checks safety
rules on every single action, not only the final result.
"""
from pathlib import Path
try:
    from lupa.lua52 import LuaRuntime
except ImportError:
    from lupa import LuaRuntime

ROOT = Path(__file__).parent

HARNESS = r'''
local O = OPTIONS
local SIDE = 16 * (O.chunks or 1)
local px, py, pz, hd = 0, 0, 0, 0
local T, actions = 0, 0
local fuel = O.fuel
local limit = O.limit
local slots = {}
for i = 1, 16 do slots[i] = nil end
local selected = 1
local removed, visited = {}, {}
local spare, turtleInspections, waitPackets = {}, {}, {}
local turnCount, digCount, attackCount = 0,0,0
local violations = {}
local packets, statuses = {}, {}
local last = nil
local lost, minedItems, atmDug = 0, 0, 0
local minedCoalBurned = 0
local moveCount, failCounter = 0, 0
local maxUsed, minY = 0, 0
local travelUpOffShaft = 0
local fuelBurnsFromBase, baseBurnsWrongSlot = 0, 0
local cargoDetail, wastedFuel = false, 0
local outputCap = O.outputCap
local outputItems, outputTotal = {}, 0
local fuelInv = {}
local shared, barrel = O.outputSide==O.fuelSide, {}
local barrelSize, wirePushes, blindSucks, wrongPushes = O.barrelSize or 27, 0,0,0
local sharedSucks, suckedItems = 0, {}
local BLOCK, BARREL, TARGET = "minecraft:coal_block", "modded:item_storage_9", "local_endpoint"
local barrelRemoved, pulledFrom, pushedInto = {}, {}, {}
local wireAttempts, wireLists = 0,0
local pendingResume = nil
local resumeChecks, resumeFails = 0, 0
local inTrip = false
local nestedTrips = 0
local gpsMovedSeen = false
local cuts, cutIndex, files, printed = O.cuts or {}, 1, {}, {}
local directories = {["/"]=true}
local saveDir = "/.chunk_dig"
local queuedMove, move
local function fault(name)
    local want = cuts[cutIndex]
    if want == name or (want and last and want == name .. ":" .. last.status) then
        cutIndex = cutIndex + 1
        coroutine.yield("POWER_CUT", name)
    end
end
local function encode(v)
    local kind=type(v)
    if kind == "string" then return string.format("%q", v) end
    if kind == "number" or kind == "boolean" then return tostring(v) end
    assert(kind == "table", kind)
    local parts={"{"}
    for k,x in pairs(v) do
        parts[#parts+1]="[" .. encode(k) .. "]=" .. encode(x) .. ","
    end
    parts[#parts+1]="}"
    return table.concat(parts)
end
textutils = {
    serialize=encode,
    unserialize=function(s)
        local f=load("return " .. s,"record","t",{})
        if f then local ok,t=pcall(f); if ok then return t end end
    end,
}
fs = {
    exists=function(path) return files[path] ~= nil or directories[path] ~= nil end,
    isDir=function(path) return directories[path] ~= nil end,
    list=function(path)
        assert(directories[path])
        local names,prefix={},path=="/" and "/" or path .. "/"
        for _,entries in ipairs({files,directories}) do
            for p in pairs(entries) do
                local name=p:sub(#prefix+1)
                if p:sub(1,#prefix)==prefix and name:match("^[^/]+$") then
                    names[#names+1]=name
                end
            end
        end
        return names
    end,
    makeDir=function(path)
        if path==saveDir and O.failFreshDirectory then error("injected fresh directory failure",0) end
        directories[path]=true
    end,
    delete=function(path)
        if path == saveDir .. "/action" then fault("before_action_clear") end
        files[path]=nil
    end,
    move=function(a,b)
        assert(not fs.exists(b))
        if directories[a] then
            if O.failArchiveMove then error("injected archive move failure",0) end
            for _,entries in ipairs({files,directories}) do
                local moving={}
                for path,value in pairs(entries) do
                    if path==a or path:sub(1,#a+1)==a .. "/" then moving[path]=value end
                end
                for path,value in pairs(moving) do
                    entries[b .. path:sub(#a+1)],entries[path]=value,nil
                end
            end
            return
        end
        local action=b==saveDir .. "/action"
        fault(action and "before_action_publish" or "before_state_publish")
        assert(files[a] and not files[b])
        files[b],files[a]=files[a],nil
        fault(action and "after_action_publish" or "after_state_publish")
    end,
    open=function(path,mode)
        if O.rejectFileOpen then error("unexpected file open",0) end
        if mode=="r" then
            if not files[path] then return nil,"missing" end
            return {readAll=function() return files[path] end,close=function() end}
        end
        assert(mode=="w")
        files[path]=""
        return {write=function(s)
            local action=path==saveDir .. "/action.tmp"
            fault(action and "before_action_write" or "before_state_write")
            -- Leave a truncated staged file when power is cut during write.
            files[path]=s:sub(1,math.floor(#s/2))
            fault(action and "during_action_write" or "during_state_write")
            files[path]=s
            fault(action and "after_action_write" or "after_state_write")
        end,close=function() end}
    end,
}
function seed_file(path,value) files[path]=value end
function filesystem_snapshot()
    local snapshot={}
    for _,entries in ipairs({files,directories}) do
        for path,value in pairs(entries) do snapshot[path]=value end
    end
    return snapshot
end
local function record(path)
    return files[path] and textutils.unserialize(files[path]:match("\n(.*)$"))
end
function latest_record()
    local a,b=record(saveDir .. "/0"),record(saveDir .. "/1")
    if a and b then return a.seq>b.seq and a or b end
    return a or b
end
-- Fixture only: seed an otherwise valid, settled at-home base checkpoint
-- as if the inbound route had arrived at this heading. No pending action.
function base_heading_fixture(h)
    local r=assert(latest_record())
    local t=r.job.tasks[#r.job.tasks]
    assert(t.kind=="base" and px==0 and py==0 and pz==0 and not fs.exists(saveDir .. "/action"))
    hd,r.job.pos.h=h,h
    local payload=textutils.serialize(r)
    local a,b=1,0
    for i=1,#payload do a=(a+payload:byte(i))%65521; b=(b+a)%65521 end
    files[saveDir .. "/" .. r.seq%2]=("QUARRY 1 state %.0f\n"):format(a*65536+b) .. payload
end
-- Rewrite the waiting checkpoint as the wired-dock version saved it:
-- dock-name metadata plus a pending one-block fuel buffer slot.
function legacy_shared_fixture(slot)
    local r=assert(latest_record())
    local t=r.job.tasks[#r.job.tasks]
    assert(t.kind=="base" and not fs.exists(saveDir .. "/action"))
    r.job.barrel="minecraft:barrel_0"
    t.sharedFuelSlot=slot
    t.intake=nil
    slots[slot]={name="minecraft:coal_block",count=1}
    local payload=textutils.serialize(r)
    local a,b=1,0
    for i=1,#payload do a=(a+payload:byte(i))%65521; b=(b+a)%65521 end
    files[saveDir .. "/" .. r.seq%2]=("QUARRY 1 state %.0f\n"):format(a*65536+b) .. payload
end
function corrupt_latest()
    local r=latest_record()
    files[saveDir .. "/" .. r.seq%2]="QUARRY 1 state 0\n{broken"
end
function corrupt_action() files[saveDir .. "/action"]="QUARRY 1 action 0\ncorrupt" end
function delete_latest()
    local r=latest_record()
    files[saveDir .. "/" .. r.seq%2]=nil
end
function different_version()
    local r=latest_record()
    local p=saveDir .. "/" .. r.seq%2
    files[p]=files[p]:gsub("^QUARRY 1 ", "QUARRY 42 ")
end
function power_change(n) if type(fuel)=="number" then fuel=fuel+n end end
function manual_choice()
    local j=record(saveDir .. "/action")
    local function at(p) return p.x==px and p.y==py and p.z==pz and p.h==hd end
    if j and at(j.before) then return j.seq,"before" end
    if j and at(j.after) then return j.seq,"after" end
end
function launch(f,...)
    local co=coroutine.create(f)
    local ok,what,event=coroutine.resume(co,...)
    assert(ok,what)
    return what,event
end

local FUEL_VALUE = {["minecraft:coal_block"] = 800, ["minecraft:coal"] = 80,
    ["minecraft:lava_bucket"] = 1000, ["test:log"] = 300}
local function key(x, y, z) return x .. "," .. y .. "," .. z end
local function v(msg) violations[#violations + 1] = msg end

local SIDE_OFF = {front = {1, 0, 0}, right = {0, 0, 1}, back = {-1, 0, 0},
    left = {0, 0, -1}, top = {0, 1, 0}}
local storage = {}
local function addStorage(side, kind)
    local o = SIDE_OFF[side]
    storage[key(o[1], o[2], o[3])] = kind
end
local function barrelStock(count)
    for i=1,barrelSize do
        if not barrel[i] then barrel[i]={name=BLOCK,count=count}; return end
    end
end
if shared then
    if not O.noOutput then addStorage(O.outputSide,"shared") end
    -- No wired dock by default: direct service must not need one.
    if O.dock then addStorage(O.outputSide=="top" and "front" or "top","dock") end
    for _,s in ipairs(O.barrelItems or {}) do barrel[s[1]]={name=s[2],count=s[3]} end
    if O.fuelStock>0 then barrelStock(O.fuelStock) end
else
    if not O.noOutput then addStorage(O.outputSide, "output") end
    if not O.noFuelInv then addStorage(O.fuelSide, "fuel") end
end
if not shared and O.fuelStock > 0 then
    fuelInv[1] = {name = "minecraft:coal_block", count = O.fuelStock}
end
function enable_shared()
    shared=true
    addStorage("back","shared")
    barrelStock(64)
end
function inv_count(name)
    local n=0
    for i=1,16 do if slots[i] and slots[i].name==name then n=n+slots[i].count end end
    return n
end
function set_barrel(i,name,count) barrel[i]={name=name,count=count} end
function barrel_total()
    local n=0
    for _,d in pairs(barrel) do n=n+d.count end
    return n
end
function barrel_count(name)
    local n=0
    for _,d in pairs(barrel) do if d.name==name then n=n+d.count end end
    return n
end
function drain_barrel()
    for i,d in pairs(barrel) do
        if d.name~=BLOCK then
            barrelRemoved[d.name]=(barrelRemoved[d.name] or 0)+d.count
            barrel[i]=nil
        end
    end
end

-- floorOffset: open air for the whole footprint from y=-1 to -floorOffset,
-- with the usual terrain shifted below it. shaft: air only in the starting
-- column down to -shaft, terrain elsewhere (the skipped-layer case).
local SHIFT = O.floorOffset or 0
local function bedrockY(x, z)
    -- Uneven floor: most cells bedrock at y=-6, some pockets at y=-5.
    if (x * 3 + z * 5) % 4 == 0 then return -5 - SHIFT end
    return -6 - SHIFT
end

local atm = {}
for _, c in ipairs(O.atm or {}) do atm[key(c[1], c[2], c[3])] = true end
local liquid = {}
for _, c in ipairs(O.liquid or {}) do liquid[key(c[1], c[2], c[3])] = c[4] or "minecraft:water" end
function clear_liquid() liquid = {} end

local function blockAt(x, y, z)
    local k = key(x, y, z)
    if spare[k] and T<spare[k].untilTime then return spare[k].name end
    if storage[k]=="dock" then return "computercraft:wired_modem_full" end
    if storage[k] then return storage[k]=="shared" and "modded:item_storage" or "minecraft:barrel" end
    if removed[k] then return nil end
    if y >= 0 then return nil end
    if liquid[k] then return liquid[k] end
    if atm[k] then return "allthemodium:allthemodium_ore" end
    if y >= -SHIFT then return nil end
    if O.shaft and x == 0 and z == 0 and y >= -O.shaft then return nil end
    if y <= bedrockY(x, z) then return "minecraft:bedrock" end
    local h = (x * 7 + z * 13 + y * 5) % 9
    if O.coalOre and h == 0 then return "minecraft:coal_ore" end
    if O.manyItems and h <= 4 then
        return "test:ore_" .. ((x * 3 + z * 7 + y * 11) % 24)
    end
    return "minecraft:stone"
end

local function dropOf(name)
    if name == "minecraft:stone" then return "minecraft:cobblestone" end
    if name == "minecraft:coal_ore" then return "minecraft:coal" end
    return name .. "_drop"
end

local VEC = {[0] = {1, 0}, {0, 1}, {-1, 0}, {0, -1}}
local function coord(dir)
    if dir == "up" then return px, py + 1, pz end
    if dir == "down" then return px, py - 1, pz end
    local d = VEC[hd]
    return px + d[1], py, pz + d[2]
end
local function parkTurtle(dir,name,seconds,tagged)
    local x,y,z=coord(dir)
    spare[key(x,y,z)]={name=name,untilTime=seconds and T+seconds or math.huge,tagged=tagged}
end
function park_turtle(...) parkTurtle(...) end
local function occupiedByTurtle(x,y,z)
    local b=spare[key(x,y,z)]
    return b and T<b.untilTime and b
end

local function tick(n)
    T = T + (n or 0.05)
    actions = actions + 1
    if actions > 3000000 then error("TIMEOUT: too many actions") end
    if O.outputGrowAt and T >= O.outputGrowAt then outputCap = 10 ^ 9 end
    if O.refillAt and T >= O.refillAt and not O.refilled then
        O.refilled = true
        if shared then barrelStock(64)
        else fuelInv[1] = {name = "minecraft:coal_block", count = 64} end
    end
end

local function used()
    local n = 0
    for i = 1, 16 do if slots[i] then n = n + 1 end end
    return n
end

-- CC inserts starting at the selected slot, wrapping, into the first
-- slot that is empty or holds the same item with room.
local function insert(name, count)
    for o = 0, 15 do
        local i = (selected - 1 + o) % 16 + 1
        local s = slots[i]
        if not s then
            local n = math.min(64, count)
            slots[i] = {name = name, count = n}
            count = count - n
        elseif s.name == name and s.count < 64 then
            local n = math.min(64 - s.count, count)
            s.count = s.count + n
            count = count - n
        end
        if count == 0 then break end
    end
    if count > 0 then lost = lost + count end
    if used() > maxUsed then maxUsed = used() end
end

local TRAVEL = {returning_to_unload = true, returning_to_refuel = true,
    resuming = true, returning_home = true}

local function requireSlot1(what)
    if selected ~= 1 then v(what .. " with slot " .. selected .. " selected") end
end

move = function(dir)
    local want=cuts[cutIndex]
    if want=="queue_move" or (want and last and want=="queue_move:" .. last.status) then
        queuedMove=dir
        fault("queue_move")
    end
    fault("before_move")
    fault("before_move_" .. dir)
    tick(0.4)
    requireSlot1("move " .. dir)
    if fuel ~= "unlimited" and fuel <= 0 then return false, "Out of fuel" end
    local x, y, z = coord(dir)
    if O.arriveOnMove==dir then
        O.arriveOnMove=nil
        parkTurtle(dir,"computercraft:turtle_advanced",15)
        return false,"Movement obstructed"
    end
    if occupiedByTurtle(x,y,z) then v("attempted move into spare turtle") end
    if blockAt(x, y, z) then return false, "Movement obstructed" end
    if O.failEvery then
        failCounter = failCounter + 1
        if failCounter % O.failEvery == 0 then
            return false, "Movement obstructed"
        end
    end
    if y >= 0 and not (x == 0 and y == 0 and z == 0) then
        v("entered home level outside home: " .. key(x, y, z))
    end
    if last and TRAVEL[last.status] and not visited[key(x, y, z)]
        and not (x == 0 and y == 0 and z == 0)
    then
        v("travel into never-visited cell " .. key(x, y, z))
    end
    if last and TRAVEL[last.status] and dir == "up"
        and not (px == 0 and pz == 0)
    then
        travelUpOffShaft = travelUpOffShaft + 1
    end
    if x < 0 or x >= SIDE or z < 0 or z >= SIDE then
        if not (x == 0 and z == 0) then v("left footprint " .. key(x, y, z)) end
    end
    px, py, pz = x, y, z
    visited[key(x, y, z)] = true
    if y < minY then minY = y end
    if fuel ~= "unlimited" then fuel = fuel - 1 end
    moveCount = moveCount + 1
    fault("after_move_" .. dir)
    fault("after_move")
    return true
end

local function dig(dir)
    digCount=digCount+1
    fault("before_dig")
    tick()
    requireSlot1("dig " .. dir)
    local x, y, z = coord(dir)
    if occupiedByTurtle(x,y,z) then v("attempted to dig spare turtle"); return false end
    local name = blockAt(x, y, z)
    if not name then return false, "Nothing to dig here" end
    if storage[key(x, y, z)] then
        v("dug storage at " .. key(x, y, z))
        return false, "Cannot break protected block"
    end
    if name == "minecraft:bedrock" then return false, "Cannot break unbreakable block" end
    if name:find("water") or name:find("lava") then v("dug a liquid at " .. key(x, y, z)); return false, "Nothing to dig here" end
    if y >= 0 then v("dug at home level " .. key(x, y, z)) end
    if x < 0 or x >= SIDE or z < 0 or z >= SIDE then
        v("dug outside footprint " .. key(x, y, z))
    end
    removed[key(x, y, z)] = true
    firstDigY = firstDigY or y
    if name == "allthemodium:allthemodium_ore" then
        atmDug = atmDug + 1
        return true -- fake player break deletes the ore
    end
    minedItems = minedItems + 1
    insert(dropOf(name), 1)
    fault("after_dig")
    return true
end

local function inspect(dir)
    tick(0.01)
    local x,y,z=coord(dir)
    local b=occupiedByTurtle(x,y,z)
    local name=blockAt(x,y,z)
    if b then
        turtleInspections[#turtleInspections+1]={time=T,dir=dir,gen=latest_record().seq}
        return true,{name=b.name,tags=b.tagged and {["computercraft:turtle"]=true} or nil}
    end
    if O.arriveAfterInspect==dir and py<0 then
        O.arriveAfterInspect=nil
        parkTurtle(dir,"test:tagged_robot",15,true)
    end
    if dir == "down" and O.inspectError then
        local e = O.inspectError
        if O.inspectErrorOnce then O.inspectError = nil end
        if e == "throw" then error("peripheral detached") end
        return false, e
    end
    if name then
        local d = {name = name}
        if name:find("water") or name:find("lava") then d.state = {level = 0} end
        return true, d
    end
    return false, "No block to inspect"
end

local function invAt(dir)
    local x, y, z = coord(dir)
    return storage[key(x, y, z)]
end

local function drop(dir, count)
    fault("before_drop")
    tick()
    local s = slots[selected]
    if not s then return false, "No items to drop" end
    local kind = invAt(dir)
    if not kind then
        lost = lost + s.count
        v("dropped items into the world")
        slots[selected] = nil
        return true
    end
    local n = math.min(count or s.count, s.count)
    if kind=="shared" then
        if O.dropFails then return false,"insertion denied" end
        for _,name in ipairs(O.refuseNames or {}) do
            if name==s.name then return false,"No space for items" end
        end
        if O.barrelCap then
            local total=0
            for _,d in pairs(barrel) do total=total+d.count end
            n=math.min(n,O.barrelCap-total)
            if n<=0 then return false,"No space for items" end
        end
        local moved=0
        for pass=1,2 do
            for i=1,barrelSize do
                local b=barrel[i]
                if (pass==1 and b and b.name==s.name) or (pass==2 and not b) then
                    local k=math.min(n-moved,64-(b and b.count or 0))
                    if k>0 then barrel[i]={name=s.name,count=(b and b.count or 0)+k}; moved=moved+k end
                end
            end
        end
        if moved==0 then return false,"No space for items" end
        n=moved
        outputItems[s.name]=(outputItems[s.name] or 0)+moved
        if O.sortAfterDeposit then
            barrel[2],barrel[3]=barrel[3],barrel[2]
            O.sortAfterDeposit=false
        end
    elseif kind == "output" then
        n = math.min(n, outputCap - outputTotal)
        if n <= 0 then return false, "No space for items" end
        outputItems[s.name] = (outputItems[s.name] or 0) + n
        outputTotal = outputTotal + n
    else
        local placed = false
        for _, st in ipairs(fuelInv) do
            if st.name == s.name then st.count = st.count + n; placed = true end
        end
        if not placed then fuelInv[#fuelInv + 1] = {name = s.name, count = n} end
    end
    s.count = s.count - n
    if s.count == 0 then slots[selected] = nil end
    fault("after_drop")
    return true
end

local function suck(dir, count)
    fault("before_suck")
    tick()
    local kind = invAt(dir)
    if not kind then v("suck with no adjacent inventory (would collect world items)") end
    if kind=="shared" then
        -- Direct suck: the storage decides what comes out (first stack in
        -- slot order here); the caller cannot pick a slot or an item.
        sharedSucks=sharedSucks+1
        if O.suckFails then return false,"extraction denied" end
        for i=1,barrelSize do
            local d=barrel[i]
            if d then
                local n=math.min(count or 64,d.count,64)
                d.count=d.count-n
                if d.count==0 then barrel[i]=nil end
                suckedItems[d.name]=(suckedItems[d.name] or 0)+n
                insert(d.name,n)
                if O.fillAfterSuck then
                    local f=O.fillAfterSuck; O.fillAfterSuck=nil
                    for j=1,barrelSize do
                        if not barrel[j] then barrel[j]={name=f[1],count=f[2]}; break end
                    end
                end
                fault("after_suck")
                return true
            end
        end
        return false,"No items to take"
    end
    if kind ~= "fuel" then return false, "No items to take" end
    for i, st in ipairs(fuelInv) do
        if st.count > 0 then
            local n = math.min(count or 64, st.count, 64)
            st.count = st.count - n
            if st.count == 0 then table.remove(fuelInv, i) end
            insert(st.name, n)
            fault("after_suck")
            return true
        end
    end
    return false, "No items to take"
end

local function kindOnSide(side)
    local turn = ({front=0,right=1,back=2,left=3})[side]
    if side=="top" then return invAt("up") end
    if side=="bottom" then return invAt("down") end
    if turn==nil then return end
    local save=hd; hd=(hd+turn)%4
    local kind=invAt("forward"); hd=save
    return kind
end
local function upgradeMasks(side)
    return O.maskUpgradeSides and (side=="left" or side=="right")
end

local function wireCall(name,method,id,from,amount,into)
    assert(name==BARREL)
    tick()
    if method=="list" then
        wireLists=wireLists+1
        local out={}
        for i,d in pairs(barrel) do out[i]={name=d.name,count=d.count} end
        return out
    end
    if method=="getItemDetail" then
        if O.detailFails then error("detail unavailable") end
        local d=barrel[id]
        return d and {name=d.name,count=d.count}
    end
    assert(id==TARGET)
    requireSlot1("wired inventory transfer")
    if method=="pushItems" then
        fault("before_wire_push")
        wireAttempts=wireAttempts+1
        assert(amount==1 and slots[into]==nil and barrel[from])
        local d=barrel[from]
        assert(d.name==BLOCK)
        if O.noTurtleInventory then error("Target is not an inventory") end
        if O.wirePushFails or from==O.virtualCoalSlot then return 0 end
        if O.lyingResult then return 1 end
        local item=d.name
        if O.wireRace then item="minecraft:gravel"; O.wireRace=false; wrongPushes=wrongPushes+1 end
        d.count=d.count-1
        if d.count==0 then barrel[from]=nil end
        slots[into]={name=item,count=1}
        if O.sortAfterFuel then
            barrel[3],barrel[5]=barrel[5],barrel[3]
            O.sortAfterFuel=false
        end
        wirePushes=wirePushes+1
        pulledFrom[wirePushes],pushedInto[wirePushes]=from,into
        fault("after_wire_push")
        return 1
    end
    error("unexpected wired method "..method)
end

local function wrapSide(side)
    if upgradeMasks(side) then return {isWireless=function() return true end} end
    if kindOnSide(side)=="dock" then
        if O.noDock then return nil end
        return {
            isWireless=function() return false end,
            getNameLocal=function() return not O.dockOff and TARGET or nil end,
            getNamesRemote=function()
                if O.noWiredBarrel then return {"speaker_0"} end
                if O.twoWiredBarrels then return {BARREL,"another_storage_1","speaker_0"} end
                return {BARREL,"speaker_0"}
            end,
            getMethodsRemote=function(name)
                if name=="speaker_0" then return {"playSound"} end
                assert(name==BARREL or name=="another_storage_1")
                local methods={"list"}
                if not O.noDetail then methods[#methods+1]="getItemDetail" end
                if not O.noPush then methods[#methods+1]="pushItems" end
                return methods
            end,
            callRemote=wireCall,
        }
    end
    local dir
    if side == "front" then dir = "forward"
    elseif side == "top" then dir = "up"
    elseif side == "bottom" then dir = "down"
    else
        local turn = ({right = 1, back = 2, left = 3})[side]
        if side == "right" and O.modem then
            return {isWireless = function() return true end}
        end
        local save = hd
        hd = (hd + turn) % 4
        local kind = invAt("forward")
        hd = save
        if kind then return {list = function() return {} end, size = function() return 27 end} end
        return nil
    end
    local kind=invAt(dir)
    if kind then
        return {list = function() return kind=="fuel" and fuelInv or outputItems end,
            size = function() return 27 end}
    end
    return nil
end

os.getComputerID = function() return 12 end
os.getComputerLabel = function() return "Test Turtle" end
os.clock = function() return T end
os.epoch = function() return 1700000000000+math.floor(T*1000) end
print = function(s) printed[#printed+1]=s end
write = function(s) printed[#printed+1]=s end
prompts = 0
read = function()
    prompts = prompts + 1
    return O.answer
end
sleep = function(n)
    tick(n)
    fault("sleep")
    if O.endAt and T >= O.endAt then coroutine.yield("TEST_END") end
    if last and (last.status == "complete" or last.status == "error"
        or last.status == "stopped" or last.status == O.stopStatus)
    then
        coroutine.yield("TEST_END")
    end
end

local modemObj = {isWireless = function() return true end}
peripheral = {
    find = function(kind, filter)
        if kind == "modem" and O.modem then
            if not filter or filter("right", modemObj) then return modemObj end
        end
        return nil
    end,
    getName = function() return "right" end,
    getType = function(side)
        if upgradeMasks(side) then return "modem" end
        local k=kindOnSide(side)
        if k=="shared" and O.noOutputCapability then return O.nonInventoryPeripheral end
        if k=="shared" then return "modded:item_storage","inventory" end
        if k=="fuel" or k=="output" then return "minecraft:barrel","inventory" end
        if k=="dock" and not O.noDock then return "modem" end
    end,
    hasType = function(side,kind)
        local k=kindOnSide(side)
        return kind=="inventory" and not upgradeMasks(side) and not O.noOutputCapability
            and (k=="shared" or k=="output" or k=="fuel")
    end,
    wrap = function(side) return wrapSide(side) end,
    call = function(side,method,...)
        local k=kindOnSide(side)
        if method=="list" and k=="shared" and not O.noOutputCapability then
            tick()
            local out={}
            for i,d in pairs(barrel) do out[i]={name=d.name,count=d.count} end
            return out
        end
        error("No peripheral attached")
    end,
}
rednet = {
    isOpen = function() return true end,
    open = function() end,
    broadcast = function(p, protocol)
        if protocol ~= "turtle_quarry_v1" then v("wrong protocol") end
        if selected ~= 1 then v("broadcast with slot " .. selected) end
        local r = p.location.relative
        if p.location.uncertain and (r or p.location.heading) then v("unverified pose published") end
        if r and (r.x ~= px or r.y ~= py or r.z ~= pz or p.location.heading ~= hd) then
            v("position drift: script " .. r.x .. "," .. r.y .. "," .. r.z
                .. " h" .. p.location.heading .. " vs true " .. px .. "," .. py
                .. "," .. pz .. " h" .. hd)
        end
        if p.inventory.totalSlots ~= 16 then v("totalSlots ~= 16") end
        if p.status=="waiting_turtle" then
            waitPackets[#waitPackets+1]={time=T,pose=key(px,py,pz)..":"..hd,gen=latest_record().seq,
                moves=moveCount,turns=turnCount,digs=digCount,attacks=attackCount,fuel=fuel}
        end
        if p.location.gps and p.location.gps.moved then gpsMovedSeen = true end
        if not last or last.status ~= p.status then
            statuses[#statuses + 1] = p.status
            if p.status == "returning_to_unload" or p.status == "returning_to_refuel" then
                if not inTrip then
                    inTrip = true
                    pendingResume = {px, py, pz, hd}
                    if p.detail == "no empty cargo slot" then cargoDetail = true end
                elseif not last or (last.status~="resumed" and last.status~="blocked" and last.status~="waiting_turtle") then
                    nestedTrips = nestedTrips + 1
                end
            elseif (p.status == "mining" or p.status == "finding_start_depth") and pendingResume then
                resumeChecks = resumeChecks + 1
                local s = pendingResume
                if s[1] ~= px or s[2] ~= py or s[3] ~= pz or s[4] ~= hd then
                    resumeFails = resumeFails + 1
                end
                pendingResume = nil
                inTrip = false
            end
        end
        last = p
        packets[#packets + 1] = p
        fault("phase")
    end,
}
gps = {locate = function()
    if O.gps then return 1000 + px + (O.gpsOffset or 0), 64 + py, 2000 + pz end
    return nil
end}

turtle = {
    select = function(i)
        if i < 1 or i > 16 then error("bad slot") end
        selected = i
        return true
    end,
    getSelectedSlot = function() return selected end,
    getFuelLevel = function() return fuel end,
    getFuelLimit = function() return fuel == "unlimited" and "unlimited" or limit end,
    getItemCount = function(i) return slots[i or selected] and slots[i or selected].count or 0 end,
    getItemSpace = function(i) local s = slots[i or selected]; return s and 64 - s.count or 64 end,
    getItemDetail = function(i)
        local s = slots[i or selected]
        if s then return {name = s.name, count = s.count} end
    end,
    transferTo = function(to, count)
        tick()
        local s, d = slots[selected], slots[to]
        if not s then return false end
        if d and d.name ~= s.name then return false end
        local n = math.min(count or s.count, s.count, d and 64 - d.count or 64)
        if n <= 0 then return false end
        if d then d.count = d.count + n else slots[to] = {name = s.name, count = n} end
        s.count = s.count - n
        if s.count == 0 then slots[selected] = nil end
        return true
    end,
    refuel = function(n)
        tick()
        local s = slots[selected]
        if not s or not FUEL_VALUE[s.name] then return false, "Items not combustible" end
        if n == 0 then return true end
        if fuel == "unlimited" then return true end
        fault("before_refuel")
        local k = math.min(n or s.count, s.count)
        for _ = 1, k do
            local before = fuel
            fuel = math.min(limit, fuel + FUEL_VALUE[s.name])
            wastedFuel = wastedFuel + (before + FUEL_VALUE[s.name] - fuel)
            if s.name == "minecraft:coal" then minedCoalBurned = minedCoalBurned + 1 end
            if s.name == "minecraft:coal_block" then
                fuelBurnsFromBase = fuelBurnsFromBase + 1
                if selected ~= 1 then baseBurnsWrongSlot = baseBurnsWrongSlot + 1 end
            end
        end
        s.count = s.count - k
        if s.count == 0 then slots[selected] = nil end
        if s.name == "minecraft:lava_bucket" then slots[selected] = {name = "minecraft:bucket", count = k} end
        fault("after_refuel")
        return true
    end,
    inspect = function() return inspect("forward") end,
    inspectUp = function() return inspect("up") end,
    inspectDown = function()
        if queuedMove then
            local dir=queuedMove; queuedMove=nil
            assert(move(dir), "deferred API move did not execute")
        end
        return inspect("down")
    end,
    detect = function() return (inspect("forward")) end,
    detectUp = function() return (inspect("up")) end,
    detectDown = function() return (inspect("down")) end,
    dig = function() return dig("forward") end,
    digUp = function() return dig("up") end,
    digDown = function() return dig("down") end,
    forward = function() return move("forward") end,
    up = function() return move("up") end,
    down = function() return move("down") end,
    turnRight = function()
        fault("before_turn"); tick(); turnCount=turnCount+1; hd=(hd+1)%4; fault("after_turn"); return true
    end,
    turnLeft = function()
        fault("before_turn"); tick(); turnCount=turnCount+1; hd=(hd+3)%4; fault("after_turn"); return true
    end,
    attack = function() attackCount=attackCount+1; return false end,
    attackUp = function() attackCount=attackCount+1; return false end,
    attackDown = function() attackCount=attackCount+1; return false end,
    drop = function(c) return drop("forward", c) end,
    dropUp = function(c) return drop("up", c) end,
    dropDown = function(c) return drop("down", c) end,
    suck = function(c) return suck("forward", c) end,
    suckUp = function(c) return suck("up", c) end,
    suckDown = function(c) return suck("down", c) end,
}

for i, s in ipairs(O.startItems or {}) do slots[i] = {name = s[1], count = s[2]} end

function results()
    -- Every diggable cell inside the footprint must be gone.
    local remaining, skipped = 0, 0
    local top = -1 - (O.skipAbove or 0)
    for x = 0, SIDE - 1 do
        for z = 0, SIDE - 1 do
            for y = -1, bedrockY(x, z) + 1, -1 do
                local n = blockAt(x, y, z)
                if n and n ~= "allthemodium:allthemodium_ore" then
                    if y > top then skipped = skipped + 1 else remaining = remaining + 1 end
                end
            end
        end
    end
    local inv = 0
    for i = 1, 16 do if slots[i] then inv = inv + slots[i].count end end
    local outMined = 0
    for name, c in pairs(outputItems) do
        if name ~= "minecraft:coal_block" then outMined = outMined + c end
    end
    return {
        x = px, y = py, z = pz, heading = hd, selected = selected,
        last = last, violations = violations, statuses = statuses,
        lost = lost, minedItems = minedItems, invItems = inv,
        outputMined = outMined, atmDug = atmDug, remaining = remaining, skipped = skipped,
        maxUsed = maxUsed, minY = minY, nestedTrips = nestedTrips,
        resumeChecks = resumeChecks, resumeFails = resumeFails,
        cargoDetail = cargoDetail, travelUpOffShaft = travelUpOffShaft,
        fuelBurnsFromBase = fuelBurnsFromBase,
        baseBurnsWrongSlot = baseBurnsWrongSlot,
        fuel = fuel, wastedFuel = wastedFuel, gpsMovedSeen = gpsMovedSeen,
        moves = moveCount, minedCoalBurned = minedCoalBurned,
        turtleInspections=turtleInspections, waitPackets=waitPackets, attacks=attackCount,
        outputCoal = outputItems["minecraft:coal"] or 0,
        cutCount = cutIndex-1, printed = printed, prompts = prompts, firstDigY = firstDigY,
        wirePushes=wirePushes, blindSucks=blindSucks, wrongPushes=wrongPushes,
        sharedSucks=sharedSucks, suckedItems=suckedItems,
        wireAttempts=wireAttempts, wireLists=wireLists,
        barrel=barrel, barrelRemoved=barrelRemoved, pulledFrom=pulledFrom, pushedInto=pushedInto,
    }
end
'''

DEFAULTS = dict(fuel=0, limit=20000, fuelStock=64, outputCap=10 ** 9,
                outputSide="back", fuelSide="top", modem=True,
                manyItems=False, coalOre=False, failEvery=None,
                stopStatus="", gps=False)


class Simulation:
    def __init__(self, **options):
        opts = dict(DEFAULTS)
        opts.update(options)
        self.opts = opts
        self.lua = lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute("OPTIONS = {}")
        self.g = g = lua.globals()
        for k, v in opts.items():
            if isinstance(v, list):
                t = lua.table()
                for i, item in enumerate(v, 1):
                    t[i] = lua.table(*item) if isinstance(item, (list, tuple)) else item
                g.OPTIONS[k] = t
            elif v is not None:
                g.OPTIONS[k] = v
        lua.execute(HARNESS)
        code = (ROOT / "chunk_dig.lua").read_text()
        for constant, option, default in [("OUTPUT_SIDE", "outputSide", "back"),
                                          ("FUEL_SIDE", "fuelSide", "back")]:
            code = code.replace(f'local {constant} = "{default}"',
                                f'local {constant} = "{opts[option]}"')
        if opts.get("maxFind"):
            assert "local MAX_FIND_DEPTH = 384" in code
            code = code.replace("local MAX_FIND_DEPTH = 384",
                                f"local MAX_FIND_DEPTH = {opts['maxFind']}")
        if opts.get("fuelExclude"):
            assert "local FUEL_EXCLUDE = {}" in code
            code = code.replace("local FUEL_EXCLUDE = {}", "local FUEL_EXCLUDE = {%s}" % ", ".join(
                f'["{name}"]=true' for name in opts["fuelExclude"]))
        # A fresh Lua closure per invocation, rather than repeatedly calling
        # a saved execution stack. The mocked world/FS outlive each process.
        self.code = code
        g.quarry_source = code
        lua.execute('shell = {execute=function(path, ...) '
                    'assert(path=="/chunk_dig"); return assert(load(quarry_source))(...) end}')

    def command(self, *args, startup=False):
        code = (ROOT / "startup.lua").read_text() if startup else self.code
        return self.g.launch(self.lua.eval("function(...) " + code + " end"), *args)

    def start(self):
        args = [str(self.opts.get("chunks", 1)), "Test Quarry"]
        if self.opts.get("anchor"):
            args.append(self.opts["anchor"])
        if self.opts.get("findFloor"):
            args.append("--find-floor")
        return self.command(*args)

    def results(self):
        r = self.g.results()
        out = {k: r[k] for k in r.keys()}
        for k in ("violations", "statuses", "printed"):
            out[k] = [r[k][i] for i in range(1, len(r[k]) + 1)]
        return out


def run(**options):
    sim = Simulation(**options)
    sim.start()
    return sim.results()


def check_complete(r, name):
    assert not r["violations"], (name, r["violations"][:5])
    assert r["last"]["status"] == "complete", (name, r["last"]["status"], r["last"]["detail"])
    assert (r["x"], r["y"], r["z"], r["heading"]) == (0, 0, 0, 0), (name, r)
    assert r["selected"] == 1, name
    assert r["lost"] == 0, (name, "items lost", r["lost"])
    assert r["invItems"] == 0, (name, "final cargo not unloaded")
    assert r["remaining"] == 0, (name, "cells skipped", r["remaining"])
    assert r["atmDug"] == 0, (name, "protected ore dug")
    assert r["nestedTrips"] == 0, (name, "recursive service trip")
    assert r["resumeFails"] == 0, (name, "did not resume at saved cell/heading")
    assert r["minY"] == -5, (name, "descended to", r["minY"])
    assert r["last"]["job"]["layer"] == 5, (name, r["last"]["job"]["layer"])
    return r


TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


@test
def all_16_slots_and_no_empty_slot_return():
    r = check_complete(run(manyItems=True), "cargo")
    assert r["maxUsed"] == 16, ("not all 16 slots used", r["maxUsed"])
    assert r["cargoDetail"], "cargo trip did not report 'no empty cargo slot'"
    assert "returning_to_unload" in r["statuses"]
    assert r["resumeChecks"] > 0
    assert r["minedItems"] == r["outputMined"], "mined items not all in output"


@test
def fuel_through_slot_1_and_low_fuel_return():
    r = check_complete(run(limit=1000, fuelStock=200), "low fuel")
    assert "returning_to_refuel" in r["statuses"], r["statuses"]
    assert r["fuelBurnsFromBase"] > 0
    assert r["baseBurnsWrongSlot"] == 0, "base fuel not burned from slot 1"
    assert r["resumeChecks"] > 0


@test
def surplus_mined_coal_unloads_and_carried_fuel_is_used():
    r = check_complete(run(limit=1000, fuelStock=200, coalOre=True), "coal")
    assert r["minedCoalBurned"] > 0, "carried mined coal was never used as fuel"
    assert r["outputCoal"] > 0, "surplus mined coal was not unloaded"
    # Every mined item was either burned as needed fuel or unloaded.
    assert r["minedItems"] == r["outputMined"] + r["minedCoalBurned"], (
        r["minedItems"], r["outputMined"], r["minedCoalBurned"])


@test
def output_full_then_available():
    r = check_complete(run(manyItems=True, outputCap=300, outputGrowAt=4000), "output")
    assert "waiting_output" in r["statuses"], r["statuses"]


@test
def empty_fuel_then_replenished():
    r = check_complete(run(fuelStock=0, refillAt=200), "fuel start")
    assert r["statuses"][:4].count("waiting_fuel") >= 1, r["statuses"][:6]
    r = check_complete(run(limit=1000, fuelStock=1, refillAt=3000), "fuel mid")
    i = r["statuses"].index("waiting_fuel")
    assert "returning_to_refuel" in r["statuses"][:i], r["statuses"][:i + 1]


@test
def unlimited_fuel():
    r = check_complete(run(fuel="unlimited", fuelStock=0), "unlimited")
    assert "returning_to_refuel" not in r["statuses"]
    assert r["last"]["reserve"] == 0


@test
def fuel_capacity_too_small_stays_home():
    r = run(limit=150)
    assert not r["violations"], r["violations"][:5]
    assert r["last"]["status"] == "error", r["last"]["status"]
    assert "fuel limit" in r["last"]["detail"], r["last"]["detail"]
    assert (r["x"], r["y"], r["z"]) == (0, 0, 0)
    assert r["selected"] == 1


@test
def no_wasted_base_fuel():
    r = check_complete(run(limit=20000), "waste")
    assert r["wastedFuel"] == 0, r["wastedFuel"]


@test
def failed_movement_without_drift():
    check_complete(run(failEvery=7, limit=1000, fuelStock=200, manyItems=True), "fail moves")


@test
def undiggable_bypass_and_relocated_descent():
    # ATM ore in the first row and directly under the layer-1 and layer-2
    # descent cells, forcing detours and off-shaft descents.
    atm = [(3, -1, 0), (0, -2, 0), (0, -3, 1), (1, -3, 0), (5, -2, 5),
           (6, -2, 5), (5, -2, 6)]
    r = check_complete(run(atm=atm, limit=1000, fuelStock=200, manyItems=True), "bypass")
    assert r["travelUpOffShaft"] > 0, "service routes never changed elevation off the shaft"


@test
def two_chunk_quarry():
    r = check_complete(run(chunks=2, limit=1000, fuelStock=200, manyItems=True), "2 chunks")
    assert r["last"]["job"]["side"] == 32 and r["last"]["job"]["area"] == 1024


@test
def storage_sides_configurable():
    for out_side, fuel_side in (("left", "right"), ("front", "back"), ("top", "left")):
        check_complete(run(outputSide=out_side, fuelSide=fuel_side,
                           manyItems=True), "sides %s/%s" % (out_side, fuel_side))


@test
def missing_inventory_refuses_to_start():
    r = run(noOutput=True)
    assert r["last"]["status"] == "error" and "output" in r["last"]["detail"]
    assert r["moves"] == 0
    r = run(noFuelInv=True)
    assert r["last"]["status"] == "error" and "fuel" in r["last"]["detail"]
    assert r["moves"] == 0


@test
def gps_marked_stale_after_moving():
    r = check_complete(run(gps=True), "gps")
    assert r["gpsMovedSeen"]


def recover(sim, count):
    outcome = sim.start()
    manual = []
    for _ in range(count):
        assert outcome[0] == "POWER_CUT", (outcome, sim.results()["printed"][-6:])
        outcome = sim.command(startup=True)
        r = sim.results()
        if r["last"]["status"] == "recovery_required":
            assert not r["last"]["location"]["relative"]
            seq, choice = sim.g.manual_choice()
            manual.append(choice)
            outcome = sim.command("resolve", str(seq), choice)
    assert outcome[0] == "TEST_END", (outcome, sim.results()["printed"][-6:])
    return check_complete(sim.results(), "restarted quarry"), manual


@test
def restart_at_moves_digs_turns_and_checkpoint_boundaries():
    cuts = [
        "before_turn", "after_turn", "before_action_write", "during_action_write",
        "after_action_write", "before_action_publish", "after_action_publish",
        "before_dig:mining", "after_dig:mining", "before_move:mining", "after_move:mining",
        "before_move_down:mining", "after_move_down:mining",
        "before_state_write:mining", "during_state_write:mining",
        "after_state_write:mining", "before_state_publish:mining",
        "after_state_publish:mining", "before_action_clear:mining",
    ]
    sim = Simulation(cuts=cuts)
    r, choices = recover(sim, len(cuts))
    assert r["cutCount"] == len(cuts)
    # A published turn intent before the API runs can also require manual
    # inspection. Definitely cover both actual sides of the turn boundary.
    assert choices[:2] == ["before", "after"], choices
    assert "recovering" in r["statuses"] and "resumed" in r["statuses"]
    assert r["minedItems"] == r["outputMined"]


@test
def restart_during_partial_unload_refuel_and_all_travel_phases():
    cuts = [
        "before_suck:refueling", "after_suck:refueling",
        "before_refuel:refueling", "after_refuel:refueling",
        "before_move:returning_to_unload", "after_move:returning_to_unload",
        "before_drop:unloading", "after_drop:unloading",
        "before_move:resuming", "after_move:resuming",
        "phase:returning_home", "before_move:returning_home", "after_move:returning_home",
        "before_drop:unloading", "after_drop:unloading",
    ]
    sim = Simulation(cuts=cuts, manyItems=True, limit=1000, fuelStock=200,
                     atm=[(0, -2, 0), (1, -3, 0)])
    r, manual = recover(sim, len(cuts))
    assert not manual
    assert r["minedItems"] == r["outputMined"]
    assert r["baseBurnsWrongSlot"] == 0 and r["fuelBurnsFromBase"] > 0
    assert r["travelUpOffShaft"] > 0 and r["resumeChecks"] > 0


@test
def restart_waiting_for_storage_and_mid_job_fuel():
    cuts = ["sleep:waiting_fuel", "sleep:waiting_output", "sleep:waiting_output"]
    sim = Simulation(cuts=cuts, fuelStock=1, refillAt=3000,
                     limit=1000, outputCap=750, outputGrowAt=5000)
    r, manual = recover(sim, len(cuts))
    assert not manual
    assert r["statuses"].index("returning_to_refuel") < r["statuses"].index("waiting_fuel")
    assert r["minedItems"] == r["outputMined"]


@test
def restart_after_partial_stack_transfer():
    cuts = ["after_drop:unloading", "sleep:waiting_output"]
    sim = Simulation(cuts=cuts, startItems=[("test:startup_cargo", 64)],
                     outputCap=20, outputGrowAt=30)
    r, manual = recover(sim, len(cuts))
    assert not manual
    assert r["minedItems"] + 64 == r["outputMined"]


@test
def shared_base_entry_and_reboot_from_every_heading():
    for heading, side in enumerate(("back", "right", "front", "left")):
        sim = Simulation(fuelSide="back", fuelStock=2, limit=1600,
                         startItems=[("test:carried", 3)], noOutputCapability=True,
                         maskUpgradeSides=True, stopStatus="waiting_output", cuts=[])
        assert sim.start()[0] == "TEST_END"
        sim.g.base_heading_fixture(heading)
        sim.g.OPTIONS.noOutputCapability = False
        before = sim.g.latest_record()["seq"]
        sim.command("status")
        r = sim.results()
        assert any(f"home back -> current {side} at heading {heading}" in p for p in r["printed"])
        assert r["heading"] == heading and sim.g.latest_record()["seq"] == before

        # If a physical turn is needed, abandon it after its new heading
        # was committed but before the journal was cleared. Otherwise
        # interrupt immediately before cargo transfer from the aligned pose.
        sim.g.OPTIONS.cuts[1] = "before_drop" if heading == 2 else "before_action_clear"
        sim.g.OPTIONS.cuts[2] = "after_drop"
        sim.g.OPTIONS.cuts[3] = "before_dig"
        assert sim.command(startup=True)[0] == "POWER_CUT"
        r = sim.results()
        assert r["moves"] == 0 and r["invItems"] == 3
        assert r["heading"] == sim.g.latest_record()["job"]["pos"]["h"]
        assert sim.command(startup=True)[0] == "POWER_CUT"
        r = sim.results()
        assert r["heading"] == 2 and r["outputMined"] == 3 and r["invItems"] == 0
        assert sim.command(startup=True)[0] == "POWER_CUT"
        r = sim.results()
        assert r["heading"] == 0 and r["fuelBurnsFromBase"] == 2 and r["fuel"] == 1600
        assert r["sharedSucks"] == 1 and r["wireAttempts"] == r["wireLists"] == 0
        assert r["outputMined"] == 3 and r["selected"] == 1 and not r["violations"]
        assert "recovery_required" not in r["statuses"]


@test
def shared_base_diagnostic_distinguishes_block_from_capability():
    for missing, expected in [(False, "block=modded:item_storage; peripheral=display; inventory=false"),
                              (True, "block=No block to inspect; peripheral=none; inventory=false")]:
        sim = Simulation(fuelSide="back", noOutput=missing, noOutputCapability=True,
                         nonInventoryPeripheral="display", stopStatus="waiting_output",
                         startItems=[("test:carried", 3)])
        assert sim.start()[0] == "TEST_END"
        sim.g.base_heading_fixture(3)
        assert sim.command(startup=True)[0] == "TEST_END"
        r = sim.results()
        assert r["last"]["status"] == "waiting_output"
        assert "home back -> current front at heading 2" in r["last"]["detail"]
        assert expected in r["last"]["detail"]
        assert r["heading"] == 2 and r["invItems"] == 3 and r["lost"] == r["moves"] == 0


@test
def shared_base_interrupted_uncommitted_turn_never_guesses_heading():
    sim = Simulation(fuelSide="back", noOutputCapability=True, maskUpgradeSides=True,
                     stopStatus="waiting_output", cuts=[], startItems=[("test:carried", 3)])
    assert sim.start()[0] == "TEST_END"
    sim.g.base_heading_fixture(3)
    sim.g.OPTIONS.noOutputCapability = False
    sim.g.OPTIONS.cuts[1] = "after_turn"
    sim.g.OPTIONS.cuts[2] = "after_drop"
    assert sim.command(startup=True)[0] == "POWER_CUT"
    assert sim.results()["heading"] == 2 and sim.g.latest_record()["job"]["pos"]["h"] == 3
    sim.command(startup=True)
    r = sim.results()
    assert r["last"]["status"] == "recovery_required" and r["heading"] == 2
    assert r["moves"] == r["outputMined"] == 0 and r["invItems"] == 3
    seq, choice = sim.g.manual_choice()
    assert choice == "after"
    assert sim.command("resolve", str(seq), choice)[0] == "POWER_CUT"
    r = sim.results()
    assert r["heading"] == 2 and r["moves"] == 0 and r["outputMined"] == 3
    assert sim.g.latest_record()["job"]["pos"]["h"] == 2 and not r["violations"]


COAL = "minecraft:coal_block"


def check_no_wired(r):
    assert r["wireAttempts"] == r["wireLists"] == r["wirePushes"] == 0
    assert not r["violations"], r["violations"][:5]


@test
def shared_direct_service_needs_no_top_peripheral():
    # Back/back shared storage with nothing at all above home: cargo is
    # unloaded with drop() and coal drawn with suck().
    sim = Simulation(fuelSide="back", limit=1600, barrelSize=400, manyItems=True)
    sim.start()
    r = check_complete(sim.results(), "direct shared back/back")
    check_no_wired(r)
    assert r["sharedSucks"] > 0 and r["fuelBurnsFromBase"] > 0
    assert sim.g.barrel_count(COAL) == 64 - r["fuelBurnsFromBase"]
    assert r["minedItems"] == sim.g.barrel_total() - sim.g.barrel_count(COAL)
    assert sim.lua.eval('peripheral.getType("top")') is None


@test
def shared_top_storage_uses_drop_up_and_suck_up_without_turning():
    sim = Simulation(outputSide="top", fuelSide="top", limit=1600, fuelStock=2,
                     stopStatus="waiting_output", noOutputCapability=True, cuts=[],
                     startItems=[("test:carried", 3)])
    assert sim.start()[0] == "TEST_END"
    sim.g.base_heading_fixture(3)
    sim.g.OPTIONS.noOutputCapability = False
    sim.g.OPTIONS.cuts[1] = "after_suck"
    sim.g.OPTIONS.cuts[2] = "before_dig"
    assert sim.command(startup=True)[0] == "POWER_CUT"
    r = sim.results()
    # Top storage needs no turn; cargo already went up, coal came down.
    assert r["heading"] == 3 and r["outputMined"] == 3 and r["sharedSucks"] == 1
    assert sim.command(startup=True)[0] == "POWER_CUT"
    r = sim.results()
    assert r["fuel"] == 1600 and r["fuelBurnsFromBase"] == 2 and r["heading"] == 0
    assert r["sharedSucks"] == 1 and r["invItems"] == 0
    check_no_wired(r)


@test
def shared_coal_mixed_with_cargo_is_reached_and_cargo_returned():
    sim = Simulation(fuelSide="back", fuelStock=0, limit=1600, barrelSize=400,
                     barrelItems=[(1, "test:cobble", 64), (2, "test:dirt", 10), (3, COAL, 20)])
    sim.start()
    r = check_complete(sim.results(), "mixed shared barrel")
    check_no_wired(r)
    # Nonfuel extracted ahead of coal is inspected, never burned, and
    # put back; only explicitly allowed coal blocks were consumed.
    assert sim.g.barrel_count("test:cobble") == 64 and sim.g.barrel_count("test:dirt") == 10
    assert r["fuelBurnsFromBase"] == 20 - sim.g.barrel_count(COAL)
    assert r["suckedItems"]["test:cobble"] >= 64 and r["fuel"] + r["moves"] == 800 * r["fuelBurnsFromBase"]
    assert r["minedItems"] + 74 + sim.g.barrel_count(COAL) == sim.g.barrel_total()


@test
def shared_burns_any_fuel_type_and_returns_the_rest():
    # Plain coal, a lava bucket and a modded fuel the script has no table
    # value for all count. The empty bucket and unneeded fuel go back.
    items = [(1, "test:junk", 64), (2, "minecraft:coal", 20),
             (3, "minecraft:lava_bucket", 1), (4, "test:log", 10)]
    sim = Simulation(fuelSide="back", fuelStock=0, limit=4000, barrelItems=items,
                     cuts=["phase:mining"])
    assert sim.start()[0] == "POWER_CUT"
    r = sim.results()
    # 20 coal (1600) + lava (1000) + 4 logs (1200); a fifth log would overflow.
    assert r["fuel"] + r["moves"] == 3800, r["fuel"]
    assert r["sharedSucks"] == 4 and r["wastedFuel"] == 0
    for name, n in [("test:junk", 64), ("minecraft:bucket", 1), ("test:log", 6),
                    ("minecraft:coal", 0), ("minecraft:lava_bucket", 0)]:
        assert sim.g.barrel_count(name) == n, (name, sim.g.barrel_count(name))
    assert sim.g.inv_count("minecraft:bucket") == sim.g.inv_count("test:log") == 0
    check_no_wired(r)


@test
def shared_fuel_exclude_list_is_never_burned():
    sim = Simulation(fuelSide="back", fuelStock=0, limit=4000, fuelExclude=["test:log"],
                     barrelItems=[(1, "test:log", 10)], startItems=[("test:log", 3)],
                     stopStatus="waiting_fuel")
    assert sim.start()[0] == "TEST_END"
    r = sim.results()
    assert r["last"]["status"] == "waiting_fuel" and r["fuel"] == 0
    assert sim.g.barrel_count("test:log") == 13 and r["invItems"] == 0
    check_no_wired(r)


@test
def shared_inaccessible_fuel_waits_with_extraction_order_explanation():
    junk = [(i, f"test:junk_{i}", 64) for i in range(1, 6)]
    sim = Simulation(fuelSide="back", fuelStock=0, barrelItems=junk + [(6, COAL, 64)],
                     startItems=[("test:carried", 2)], stopStatus="waiting_fuel")
    assert sim.start()[0] == "TEST_END"
    r = sim.results()
    detail = r["last"]["detail"]
    assert r["last"]["status"] == "waiting_fuel"
    assert "no burnable fuel reached by direct suck" in detail, detail
    assert "extraction order" in detail and "fuel-only inventory" in detail
    assert r["sharedSucks"] == 4 and r["fuelBurnsFromBase"] == 0 and r["fuel"] == 0
    # Everything pulled went back; the coal was never reached, never lost.
    for _, name, n in junk:
        assert sim.g.barrel_count(name) == n
    assert sim.g.barrel_count(COAL) == 64 and sim.g.barrel_count("test:carried") == 2
    assert r["invItems"] == r["lost"] == r["moves"] == 0 and r["selected"] == 1
    check_no_wired(r)


@test
def shared_repeated_nonfuel_extraction_is_bounded_and_slow():
    sim = Simulation(fuelSide="back", fuelStock=0, barrelItems=[(1, "test:junk", 64)],
                     stopStatus="", endAt=600)
    assert sim.start()[0] == "TEST_END"
    r = sim.results()
    assert r["last"]["status"] == "waiting_fuel"
    assert "lists no recognised fuel" in r["last"]["detail"], r["last"]["detail"]
    # Each attempt is at most INTAKE_PULLS sucks (here 1 hit + 1 empty),
    # then a 60 second hold: never a tight suck/return loop.
    assert 4 <= r["sharedSucks"] <= 2 * (600 // 60 + 1), r["sharedSucks"]
    assert sim.g.barrel_count("test:junk") == 64 and r["invItems"] == r["lost"] == 0
    assert r["suckedItems"]["test:junk"] == 64 * (r["sharedSucks"] // 2)
    check_no_wired(r)
    # Adding coal later is picked up and the job finishes.
    sim.g.OPTIONS.endAt = None
    sim.g.set_barrel(2, COAL, 64)
    assert sim.command(startup=True)[0] == "TEST_END"
    r = check_complete(sim.results(), "coal added later")
    assert sim.g.barrel_count("test:junk") == 64


@test
def shared_empty_storage_reports_waiting_fuel():
    r = run(fuelSide="back", fuelStock=0, stopStatus="waiting_fuel")
    assert r["last"]["status"] == "waiting_fuel"
    assert "gave no items" in r["last"]["detail"], r["last"]["detail"]
    assert r["sharedSucks"] == 1 and r["moves"] == 0
    check_no_wired(r)


@test
def shared_full_barrel_frees_a_slot_by_burning_fuel():
    sim = Simulation(fuelSide="back", fuel=0, limit=1600, fuelStock=0,
                     barrelItems=[(1, COAL, 2), (2, "test:keep", 64)],
                     barrelSize=2, startItems=[("test:carried", 3)], cuts=["phase:mining"])
    assert sim.start()[0] == "POWER_CUT"
    r = sim.results()
    assert r["outputMined"] == 3 and r["fuel"] + r["moves"] == 1600 and r["fuelBurnsFromBase"] == 2
    assert r["barrel"][2]["count"] == 64 and r["barrel"][1]["name"] == "test:carried"
    assert sim.g.inv_count("test:carried") == 0 and r["selected"] == 1
    check_no_wired(r)


@test
def shared_full_or_rejecting_storage_retains_cargo():
    full = [(i, f"test:full_{i}", 64) for i in range(1, 28)]
    for opts, detail in [
        (dict(barrelItems=full), "cargo retained"),
        (dict(dropFails=True), "insertion denied"),
        (dict(fuel="unlimited", barrelItems=full), "cargo retained"),
        (dict(barrelItems=full, startItems=[(f"test:carried_{i}", 1) for i in range(16)]),
         "no temporary slot"),
    ]:
        opts.setdefault("startItems", [("test:carried", 3)])
        s = Simulation(fuelSide="back", fuelStock=0, stopStatus="waiting_output", **opts)
        s.start()
        r = s.results()
        sim_count = lambda _r, name: s.g.barrel_count(name)
        assert r["last"]["status"] == "waiting_output" and detail in r["last"]["detail"], \
            (opts.keys(), r["last"]["detail"])
        assert r["invItems"] == sum(n for _, n in opts["startItems"])
        # Pulled stacks may have been returned, but no cargo was unloaded.
        assert r["lost"] == r["moves"] == 0 and r["selected"] == 1
        if "barrelItems" in opts:
            for _, name, n in opts["barrelItems"]:
                assert sim_count(r, name) == n
        check_no_wired(r)
    sim = Simulation(fuelSide="back", fuelStock=0, fuel="unlimited", barrelItems=full,
                     startItems=[("test:carried", 1)], stopStatus="waiting_output")
    assert sim.start()[0] == "TEST_END"
    sim.g.drain_barrel()
    assert sim.command(startup=True)[0] == "TEST_END"
    check_complete(sim.results(), "shared output cleared")


@test
def shared_partial_unload_retries_only_the_remaining_cargo():
    sim = Simulation(fuelSide="back", fuel="unlimited", fuelStock=0, barrelSize=1,
                     barrelItems=[(1, "test:carried", 63)],
                     startItems=[("test:carried", 4)], stopStatus="waiting_output",
                     cuts=["after_drop", "before_dig"])
    assert sim.start()[0] == "POWER_CUT"
    r = sim.results()
    assert r["outputMined"] == 1 and r["invItems"] == 3 and r["barrel"][1]["count"] == 64
    assert sim.command(startup=True)[0] == "TEST_END"
    assert sim.results()["last"]["status"] == "waiting_output"
    sim.g.drain_barrel()
    assert sim.command(startup=True)[0] == "POWER_CUT"
    r = sim.results()
    assert r["outputMined"] == 4 and r["invItems"] == 0 and r["barrel"][1]["count"] == 3
    check_no_wired(r)


@test
def shared_partial_returns_keep_what_the_storage_refuses():
    # A hopper fills the barrel during intake, so only part of the pulled
    # nonfuel stack fits back. The rest stays in the turtle as cargo.
    sim = Simulation(fuelSide="back", fuelStock=0, barrelSize=3, barrelCap=65,
                     barrelItems=[(1, "test:junk", 64), (2, COAL, 1)],
                     fillAfterSuck=["test:hopper", 30], cuts=["phase:mining"])
    assert sim.start()[0] == "POWER_CUT"
    r = sim.results()
    assert r["fuel"] + r["moves"] == 800 and r["fuelBurnsFromBase"] == 1
    assert sim.g.barrel_count("test:hopper") == 30 and sim.g.barrel_count("test:junk") == 35
    assert sim.g.inv_count("test:junk") == 29 and r["lost"] == 0 and r["selected"] == 1
    check_no_wired(r)
    # A barrel that refuses a pulled item outright: kept, reported, never
    # dropped into the world or burned.
    r = run(fuelSide="back", fuelStock=0, stopStatus="", endAt=400, refuseNames=["test:sticky"],
            barrelItems=[(1, "test:sticky", 5)])
    assert r["last"]["status"] == "waiting_output", r["last"]["status"]
    assert "cargo retained" in r["last"]["detail"], r["last"]["detail"]
    assert "rejected item(s) the storage would not take back" in r["last"]["detail"] \
        or "gave no items" in r["last"]["detail"], r["last"]["detail"]
    assert r["invItems"] == 5 and r["lost"] == r["moves"] == r["fuel"] == 0
    assert r["sharedSucks"] <= 2 * (400 // 60 + 1)
    check_no_wired(r)


@test
def shared_reboot_during_intake_never_duplicates_or_unloads_fuel():
    cuts = ["before_suck", "after_suck", "after_suck", "before_refuel", "after_refuel",
            "before_drop", "after_drop", "after_suck", "after_refuel"]
    sim = Simulation(fuelSide="back", cuts=cuts, fuelStock=0, limit=1600, barrelSize=400,
                     manyItems=True, startItems=[("test:carried", 5)],
                     barrelItems=[(1, "test:junk", 64), (2, "test:dirt", 7), (3, COAL, 30)])
    r, manual = recover(sim, len(cuts))
    r = check_complete(r, "intake reboots")
    assert not manual and r["cutCount"] == len(cuts)
    assert sim.g.barrel_count("test:junk") == 64 and sim.g.barrel_count("test:dirt") == 7
    # Every coal block that left the barrel was burned exactly once;
    # none was unloaded back as cargo or duplicated.
    assert 30 - sim.g.barrel_count(COAL) == r["fuelBurnsFromBase"]
    assert r["fuel"] + r["moves"] == 800 * r["fuelBurnsFromBase"]
    assert sim.g.barrel_total() == 64 + 7 + 5 + sim.g.barrel_count(COAL) + r["minedItems"]
    check_no_wired(r)


@test
def shared_missing_storage_never_sucks_world_items():
    r = run(fuelSide="back", fuelStock=0, noOutput=True, stopStatus="waiting_output",
            startItems=[("test:carried", 2)])
    assert r["last"]["status"] in ("waiting_output", "error")
    assert r["sharedSucks"] == 0 and r["invItems"] == 2 and r["lost"] == 0


@test
def shared_legacy_wired_checkpoint_resumes_directly():
    # An existing back/back job saved by the wired-dock version: keeps its
    # home and dock-name metadata, finishes a pending one-block buffer.
    sim = Simulation(fuelSide="back", fuelStock=0, limit=1600, stopStatus="waiting_fuel")
    assert sim.start()[0] == "TEST_END"
    home = dict(sim.g.latest_record()["job"]["home"] or {}) if sim.g.latest_record()["job"]["home"] else None
    sim.lua.execute('legacy_shared_fixture(4)')
    sim.g.set_barrel(1, COAL, 10)
    assert sim.command(startup=True)[0] == "TEST_END"
    r = check_complete(sim.results(), "legacy wired checkpoint")
    job = sim.g.latest_record()["job"]
    assert job["barrel"] == "minecraft:barrel_0"
    if home is not None:
        assert dict(job["home"]) == home
    assert r["fuelBurnsFromBase"] == 1 + 10 - sim.g.barrel_count(COAL)
    check_no_wired(r)


@test
def shared_migration_is_explicit_home_only_and_restart_safe():
    sim = Simulation(fuelStock=0, stopStatus="waiting_fuel", cuts=[])
    # Wait on an ordinary published legacy checkpoint first, then arm
    # interruptions specifically for the migration.
    assert sim.start()[0] == "TEST_END"
    sim.code = sim.code.replace('local FUEL_SIDE = "top"', 'local FUEL_SIDE = "back"')
    sim.g.quarry_source = sim.code
    assert sim.command(startup=True)[0] == "TEST_END"
    assert sim.g.latest_record()["job"]["fuel"] == "top"
    sim.g.OPTIONS.noOutputCapability = True
    sim.command("migrate-shared")
    assert sim.g.latest_record()["job"]["fuel"] == "top"
    sim.g.OPTIONS.noOutputCapability = False
    sim.g.enable_shared()
    # Error telemetry changed the last status; unqualified hooks here only
    # fire when the explicitly invoked migration actually writes.
    sim.lua.execute('OPTIONS.cuts[1]="before_state_publish"; OPTIONS.cuts[2]="after_state_publish"')
    assert sim.command("migrate-shared")[0] == "POWER_CUT"
    assert sim.g.latest_record()["job"]["fuel"] == "top"
    assert sim.command("migrate-shared")[0] == "POWER_CUT"
    job = sim.g.latest_record()["job"]
    assert job["fuel"] == "back" and job["barrel"] is None
    assert sim.results()["moves"] == 0
    assert sim.command(startup=True)[0] == "TEST_END"
    check_complete(sim.results(), "migrated legacy checkpoint")

    for cut, detail in [("before_turn", "Resolve the pending action"),
                        ("after_state_publish:mining", "original home")]:
        away = Simulation(cuts=[cut])
        assert away.start()[0] == "POWER_CUT"
        before = away.results()["moves"]
        away.command("migrate-shared")
        assert detail in away.results()["last"]["detail"], away.results()["last"]["detail"]
        assert away.g.latest_record()["job"]["fuel"] == "top" and away.results()["moves"] == before


@test
def resume_drains_a_previously_queued_move_before_reconciling():
    sim = Simulation(cuts=["queue_move:mining"])
    r, manual = recover(sim, 1)
    assert not manual and r["minedItems"] == r["outputMined"]


def check_turtle_wait(r, direction, minimum=60):
    packets = list(r["waitPackets"].values())
    assert packets and packets[-1]["time"] - packets[0]["time"] >= minimum - 6
    for field in ("pose", "gen", "moves", "turns", "digs", "attacks", "fuel"):
        assert all(p[field] == packets[0][field] for p in packets), field
    assert max(b["time"] - a["time"] for a, b in zip(packets, packets[1:])) < 11
    assert any(f"waiting_turtle: {direction} blocked by" in p for p in r["printed"])
    assert not r["violations"], r["violations"]
    return packets


@test
def collision_down_waits_two_cycles_without_progress():
    sim = Simulation(cuts=["before_dig"])
    sim.g.park_turtle("down", "computercraft:turtle_normal", 70)
    assert sim.start()[0] == "POWER_CUT"
    r = sim.results()
    packets = check_turtle_wait(r, "down", 120)
    checks = list(r["turtleInspections"].values())
    assert len(checks) == 2 and all(c["dir"] == "down" for c in checks)
    assert 60 <= checks[1]["time"] - checks[0]["time"] < 61
    assert sim.g.latest_record()["seq"] == packets[0]["gen"]
    assert r["moves"] == r["minedItems"] == r["attacks"] == 0
    assert sim.command(startup=True)[0] == "TEST_END"
    check_complete(sim.results(), "quarry after downward turtle clears")


@test
def collision_front_arrives_between_initial_inspect_and_dig():
    sim = Simulation(arriveAfterInspect="forward",
                     cuts=["phase:waiting_turtle", "before_dig"])
    assert sim.start()[0] == "POWER_CUT"
    r = sim.results()
    assert r["last"]["status"] == "waiting_turtle" and "test:tagged_robot" in r["last"]["detail"]
    saved = sim.g.latest_record()["seq"]
    assert sim.command(startup=True)[0] == "POWER_CUT"
    r = sim.results()
    check_turtle_wait(r, "front")
    assert sim.g.latest_record()["seq"] == saved
    assert r["moves"] == 1 and r["minedItems"] == 1 and r["attacks"] == 0


@test
def collision_after_failed_move_does_not_attack_or_dig_turtle():
    sim = Simulation(arriveOnMove="down", cuts=["after_move_down"])
    assert sim.start()[0] == "POWER_CUT"
    r = sim.results()
    check_turtle_wait(r, "down")
    assert r["moves"] == r["minedItems"] == 1 and r["attacks"] == 0


@test
def collision_rechecks_travel_target_on_reboot_to_and_from_home():
    for direction, phase in [("up", "returning_to_unload"), ("down", "resuming")]:
        sim = Simulation(manyItems=True, cuts=[f"before_move_{direction}:{phase}",
                         "sleep:waiting_turtle", f"after_move_{direction}:{phase}"])
        assert sim.start()[0] == "POWER_CUT"
        sim.g.park_turtle(direction, "computercraft:turtle_advanced", 30)
        before = sim.results()
        saved = sim.g.latest_record()["seq"]
        assert sim.command(startup=True)[0] == "POWER_CUT"
        assert sim.results()["last"]["status"] == "waiting_turtle"
        # Recovery first resolves the previously journaled but unexecuted
        # move. It can commit that result, but the wait itself must not.
        assert sim.g.latest_record()["seq"] == saved + 1
        assert sim.command(startup=True)[0] == "POWER_CUT"
        r = sim.results()
        check_turtle_wait(r, direction)
        assert r["moves"] == before["moves"] + 1 and r["attacks"] == before["attacks"]
        assert r["minedItems"] == before["minedItems"]
        assert sim.command(startup=True)[0] == "TEST_END"
        check_complete(sim.results(), f"travel resumed after {direction} turtle")


@test
def gps_anchors_unlimited_moves_but_not_turns():
    cuts = ["before_move:starting", "after_move:starting",
            "before_move:mining", "after_move:mining", "after_turn:mining"]
    sim = Simulation(cuts=cuts, fuel="unlimited", gps=True, anchor="east")
    r, manual = recover(sim, len(cuts))
    assert manual == ["after"], manual
    assert r["minedItems"] == r["outputMined"]


@test
def unresolved_actions_refuse_to_move_and_can_be_verified_manually():
    for options, alter in [({"fuel": "unlimited"}, None),
                           ({}, ("power_change", -5)),
                           ({"fuel": "unlimited", "gps": True, "anchor": "east"},
                            ("gpsOffset", 10))]:
        sim = Simulation(cuts=["after_move:mining"], **options)
        assert sim.start()[0] == "POWER_CUT"
        moves = sim.results()["moves"]
        if alter:
            name, value = alter
            if name == "power_change":
                sim.g.power_change(value)
            else:
                sim.g.OPTIONS[name] = value
        assert sim.command(startup=True)[0] is None
        r = sim.results()
        assert r["last"]["status"] == "recovery_required" and r["moves"] == moves
        assert r["last"]["location"]["uncertain"]
        sim.command("status")
        assert any("Before:" in line and "After:" in line for line in sim.results()["printed"])
        if alter and alter[0] == "gpsOffset":
            sim.g.OPTIONS.gpsOffset = 0
        seq, which = sim.g.manual_choice()
        assert sim.command("resolve", str(seq + 1), which)[0] is None
        assert sim.results()["moves"] == moves
        assert sim.command("resolve", str(seq), which)[0] == "TEST_END"
        check_complete(sim.results(), "operator-verified resume")


@test
def absent_corrupt_torn_and_completed_checkpoints():
    sim = Simulation()
    sim.g.turtle.select(5)
    assert sim.command(startup=True)[0] is None
    assert sim.results()["selected"] == 5
    sim.command("resume")
    assert "No active quarry checkpoint" in sim.results()["printed"]
    assert sim.results()["moves"] == 0 and sim.g.latest_record() is None

    sim = Simulation(cuts=["during_state_write"])
    assert sim.start()[0] == "POWER_CUT"
    sim.command(startup=True)
    assert sim.results()["last"]["status"] == "recovery_required"
    assert sim.results()["moves"] == 0

    for damage in ("corrupt_latest", "corrupt_action", "delete_latest", "different_version"):
        sim = Simulation(cuts=["after_move:mining"])
        assert sim.start()[0] == "POWER_CUT"
        assert sim.g.latest_record() is not None
        sim.g[damage]()
        before = sim.results()["moves"]
        sim.command(startup=True)
        r = sim.results()
        assert r["last"]["status"] == "recovery_required"
        assert r["moves"] == before

    sim = Simulation(cuts=["phase:complete"])
    assert sim.start()[0] == "POWER_CUT"
    before = check_complete(sim.results(), "completion committed")
    assert sim.g.latest_record()["job"]["done"]
    assert sim.command(startup=True)[0] is None
    sim.command("resume")
    sim.start()  # An explicit new job must also refuse to overwrite it.
    r = sim.results()
    assert r["moves"] == before["moves"] and r["outputMined"] == before["outputMined"]
    assert "Saved job is completed" in r["printed"]
    archived = dict(sim.g.filesystem_snapshot().items())
    sim.command("archive")
    assert dict(sim.g.filesystem_snapshot().items()) == relocated(archived)
    assert sim.command(startup=True)[0] is None
    assert sim.results()["moves"] == before["moves"]


SAVE = "/.chunk_dig"
ARCHIVE = SAVE + "-archive-"


def relocated(snapshot, suffix="01"):
    return {ARCHIVE + suffix + p[len(SAVE):] if p == SAVE or p.startswith(SAVE + "/") else p: v
            for p, v in snapshot.items()}


@test
def archive_moves_the_entire_corrupt_job_and_auto_leaves_it_alone():
    sim = Simulation(cuts=["before_move_down"])
    assert sim.start()[0] == "POWER_CUT"
    sim.g.corrupt_latest()
    sim.g.fs.makeDir(SAVE + "/notes")
    sim.g.seed_file(SAVE + "/notes/operator", "retain this too")
    sim.g.seed_file(SAVE + "/0.tmp", "interrupted staged write")
    sim.g.seed_file("/chunk_dig", "installed program")
    sim.g.seed_file("/startup.lua", "existing startup")
    sim.g.turtle.select(6)
    saved = dict(sim.g.filesystem_snapshot().items())
    assert all(SAVE + p in saved for p in ("/0", "/1", "/action", "/paired"))
    before = sim.results()
    sim.g.OPTIONS.rejectFileOpen = True
    assert sim.command("archive")[0] is None
    assert sim.results()["printed"][-1] == "Archived quarry job to " + ARCHIVE + "01"
    assert dict(sim.g.filesystem_snapshot().items()) == relocated(saved)
    sim.command("status")
    assert sim.results()["printed"][-1] == "No saved quarry job"
    assert sim.command(startup=True)[0] is None
    after = sim.results()
    for key in ("x", "y", "z", "heading", "moves", "minedItems", "selected", "invItems", "fuel"):
        assert after[key] == before[key], key
    assert dict(sim.g.filesystem_snapshot().items()) == relocated(saved)


@test
def archive_numbers_above_the_highest_suffix_and_never_overwrites_paths():
    sim = Simulation()
    sim.g.fs.makeDir(ARCHIVE + "01")
    sim.g.seed_file(ARCHIVE + "01/note", "prior archive")
    sim.g.seed_file(ARCHIVE + "03", "occupied by a file")
    sim.g.seed_file(ARCHIVE + "99.tmp", "not a numbered archive")
    for suffix in ("04", "100", "900719925474099300000"):
        if suffix == "100":
            sim.g.fs.makeDir(ARCHIVE + "99")
        elif suffix != "04":
            sim.g.fs.makeDir(ARCHIVE + "900719925474099299999")
        sim.g.fs.makeDir(SAVE)
        sim.g.seed_file(SAVE + "/action.tmp", "incomplete job")
        saved = dict(sim.g.filesystem_snapshot().items())
        sim.command("archive")
        assert dict(sim.g.filesystem_snapshot().items()) == relocated(saved, suffix)
        assert sim.results()["printed"][-1] == "Archived quarry job to " + ARCHIVE + suffix


@test
def archive_rejects_extra_arguments_non_directory_and_move_failure():
    sim = Simulation(startItems=[("test:cargo", 3)])
    sim.g.turtle.select(5)
    saved = dict(sim.g.filesystem_snapshot().items())
    sim.command("archive")
    assert sim.results()["printed"][-1] == "No saved quarry job to archive."
    assert dict(sim.g.filesystem_snapshot().items()) == saved
    sim.g.seed_file(SAVE, "not a directory")
    saved = dict(sim.g.filesystem_snapshot().items())
    for args, expected in [(("archive", "extra"), "Usage: chunk_dig archive"),
                           (("archive",), "not a directory"),
                           (("new", "1"), "not a directory")]:
        sim.command(*args)
        assert expected in sim.results()["printed"][-1]
        assert dict(sim.g.filesystem_snapshot().items()) == saved
        assert sim.results()["selected"] == 5

    sim = Simulation(cuts=["after_state_publish"])
    assert sim.start()[0] == "POWER_CUT"
    sim.g.OPTIONS.failArchiveMove = True
    sim.g.turtle.select(5)
    saved = dict(sim.g.filesystem_snapshot().items())
    for args in [("archive",), ("new", "2")]:
        sim.command(*args)
        r = sim.results()
        assert "injected archive move failure" in r["printed"][-1]
        assert not any("Archived quarry job" in msg for msg in r["printed"])
        assert dict(sim.g.filesystem_snapshot().items()) == saved
        assert r["moves"] == 0 and r["selected"] == 5


@test
def new_without_prior_state_matches_numeric_start():
    def native(value):
        return {k: native(v) for k, v in value.items()} if hasattr(value, "items") else value

    def start(args):
        sim = Simulation(gps=True, cuts=["after_state_publish"])
        assert sim.command(*args)[0] == "POWER_CUT"
        assert not any(p.startswith(ARCHIVE) for p in sim.g.filesystem_snapshot().keys())
        return native(sim.g.latest_record())

    args = ("2", "Mining Quarry 02", "east")
    assert start(("new", *args)) == start(args)


@test
def new_archives_the_old_job_and_uses_current_home_and_settings():
    sim = Simulation(gps=True, anchor="north", cuts=["after_move:starting", "after_state_publish"])
    assert sim.start()[0] == "POWER_CUT"
    sim.g.turtle.turnRight()
    assert (sim.results()["y"], sim.results()["heading"]) == (-1, 1)
    old = sim.g.latest_record()["job"]
    assert old["anchor"]["y"] == 64 and old["anchor"]["h"] == 0 and old["fuel"] == "top"
    saved = dict(sim.g.filesystem_snapshot().items())
    sim.command("2", "Refuse overwrite", "east")
    assert "A saved quarry exists" in sim.results()["printed"][-1]
    assert dict(sim.g.filesystem_snapshot().items()) == saved

    sim.g.corrupt_latest()
    saved = dict(sim.g.filesystem_snapshot().items())
    sim.code = sim.code.replace('local FUEL_SIDE = "top"', 'local FUEL_SIDE = "back"')
    assert sim.command("new", "2", "Mining Quarry 02", "east")[0] == "POWER_CUT"
    r = sim.g.latest_record()
    job = r["job"]
    assert r["seq"] == 1 and job["layer"] == job["total"] == job["trips"] == 0
    assert job["chunks"] == 2 and job["name"] == "Mining Quarry 02" and job["fuel"] == "back"
    assert job["created"] != old["created"]
    assert tuple(job["anchor"][k] for k in ("x", "y", "z", "h")) == (1000, 63, 2000, 1)
    for field in ("home", "pos"):
        assert tuple(job[field][k] for k in ("x", "y", "z", "h")) == (0, 0, 0, 0)
    assert len(job["tasks"]) == 1 and job["tasks"][1]["stage"] == "start"
    current = dict(sim.g.filesystem_snapshot().items())
    assert {p: v for p, v in current.items() if p != SAVE and not p.startswith(SAVE + "/")} == relocated(saved)


@test
def new_preflight_errors_leave_prior_state_untouched():
    sim = Simulation(cuts=["after_state_publish"])
    assert sim.start()[0] == "POWER_CUT"
    saved = dict(sim.g.filesystem_snapshot().items())
    sim.g.turtle.select(5)
    for args, expected in [
        ((), "Usage: chunk_dig new"),
        (("0",), "Invalid quarry size"), (("65",), "Invalid quarry size"),
        (("1.5",), "Invalid quarry size"), (("x",), "Invalid quarry size"),
        (("2", "Name", "up"), "Invalid quarry size or cardinal facing"),
        (("2", "Name", "east", "extra"), "Usage: chunk_dig new"),
        (("2", "a" * 201), "Job name is too long"),
        (("2", "Name", "east"), "GPS home fix unavailable"),
    ]:
        sim.command("new", *args)
        assert expected in sim.results()["printed"][-1]
        assert sim.results()["selected"] == 5
        assert dict(sim.g.filesystem_snapshot().items()) == saved
    sim.code = sim.code.replace('local OUTPUT_SIDE = "back"', 'local OUTPUT_SIDE = "bottom"')
    sim.command("new", "2")
    assert "Invalid output or fuel side" in sim.results()["printed"][-1]
    assert dict(sim.g.filesystem_snapshot().items()) == saved

    sim = Simulation(limit=100, cuts=["after_state_publish"])
    assert sim.start()[0] == "POWER_CUT"
    saved = dict(sim.g.filesystem_snapshot().items())
    sim.command("new", "2")
    assert "fuel limit is 100" in sim.results()["printed"][-1]
    assert dict(sim.g.filesystem_snapshot().items()) == saved


@test
def new_startup_failure_after_archive_does_not_restore_or_resume():
    sim = Simulation(cuts=["after_state_publish"])
    assert sim.start()[0] == "POWER_CUT"
    saved = dict(sim.g.filesystem_snapshot().items())
    sim.g.OPTIONS.failFreshDirectory = True
    sim.command("new", "2")
    r = sim.results()
    assert r["printed"][-2:] == ["Archived quarry job to " + ARCHIVE + "01",
                                   "error: injected fresh directory failure"]
    assert r["moves"] == 0 and r["minedItems"] == 0
    assert sim.command(startup=True)[0] is None
    assert dict(sim.g.filesystem_snapshot().items()) == relocated(saved)


# ---------------------------------------------------------------- --find-floor
FF = dict(findFloor=True, answer="yes")


def check_floor(r, name, first, shift=0):
    """Completed find-floor job: mining started at layer `first` (the first
    diggable block below the starting column) and cleared the whole footprint
    from there down. `shift` lowers the mocked bedrock floor."""
    assert not r["violations"], (name, r["violations"][:5])
    assert r["last"]["status"] == "complete", (name, r["last"]["status"], r["last"]["detail"])
    assert (r["x"], r["y"], r["z"], r["heading"]) == (0, 0, 0, 0), (name, r)
    assert r["selected"] == 1 and r["lost"] == 0 and r["invItems"] == 0, name
    assert r["remaining"] == 0, (name, "cells skipped below the floor", r["remaining"])
    assert r["atmDug"] == 0 and r["nestedTrips"] == 0, name
    assert r["resumeFails"] == 0, (name, "did not resume at saved cell/heading")
    assert r["minY"] == -5 - shift, (name, "descended to", r["minY"])
    job = r["last"]["job"]
    assert job["layer"] == 5 + shift, (name, job["layer"])
    assert job["firstLayer"] == first and job["findFloor"] == 384, (name, job["firstLayer"])
    assert r["firstDigY"] == -first, (name, "first dig at", r["firstDigY"])
    return r


@test
def find_floor_terrain_immediately_below_home():
    r = check_floor(run(**FF), "immediate terrain", 1)
    assert r["prompts"] == 1
    assert any("cannot prove the whole footprint" in str(p) for p in r["printed"])
    # Same work as an ordinary start: nothing above layer 1 to skip.
    plain = check_complete(run(), "plain")
    assert plain["prompts"] == 0 and plain["last"]["job"]["firstLayer"] is None
    assert r["minedItems"] == plain["minedItems"]


@test
def find_floor_several_empty_layers_then_terrain():
    r = check_floor(run(floorOffset=4, **FF), "open air", 5, shift=4)
    i = r["statuses"].index("finding_start_depth")
    assert "mining" in r["statuses"][i:], r["statuses"]
    # Full footprint from the floor level down: every cell was mined.
    assert r["remaining"] == 0 and r["skipped"] == 0


@test
def find_floor_skips_upper_layers_seen_only_outside_the_column():
    # Air only in the starting column; terrain elsewhere above the floor is
    # deliberately skipped (the documented limitation), everything from the
    # first mined level down is cleared.
    r = check_floor(run(shaft=3, skipAbove=3, **FF), "shaft", 4)
    assert r["skipped"] == 16 * 16 * 3 - 3, r["skipped"]


@test
def find_floor_service_trips_use_descent_and_original_dock():
    # 200 fuel and an empty fuel store: the search runs low at depth 84,
    # returns up the recorded column, waits for fuel at the original dock,
    # then returns to the exact saved search cell.
    sim = Simulation(floorOffset=100, fuel=200, fuelStock=0, limit=1000, manyItems=True,
                     stopStatus="waiting_fuel", cuts=[], **FF)
    assert sim.start()[0] == "TEST_END"
    r = sim.results()
    assert (r["x"], r["y"], r["z"]) == (0, 0, 0) and not r["violations"]
    assert "returning_to_refuel" in r["statuses"] and "mining" not in r["statuses"]
    sim.command("status")
    assert any("searching at depth 84 (search)" in str(p) for p in sim.results()["printed"])
    sim.g.OPTIONS.refillAt = 0
    sim.g.OPTIONS.stopStatus = ""
    assert sim.command(startup=True)[0] == "TEST_END"
    r = check_floor(sim.results(), "deep floor with trips", 101, shift=100)
    first = r["statuses"].index("mining")
    assert "returning_to_refuel" in r["statuses"][:first]
    assert r["resumeChecks"] >= 2, r["resumeChecks"]  # search trip and later trips
    assert "returning_to_unload" in r["statuses"][first:]
    assert r["prompts"] == 1  # resume never asked again


@test
def find_floor_fuel_reserve_covers_climb_back():
    sim = Simulation(floorOffset=100, fuel=200, fuelStock=0, stopStatus="waiting_fuel", cuts=[], **FF)
    assert sim.start()[0] == "TEST_END"
    r = sim.results()
    # Turned back with the reserve intact rather than descending further.
    assert r["minY"] == -84 and r["fuel"] >= 200 - 2 * 84, (r["minY"], r["fuel"])
    assert r["moves"] == 2 * 84 and r["minedItems"] == 0


@test
def find_floor_pauses_on_liquid_then_continues_when_cleared():
    for spec, depth in [((0, -3, 0), 2), ((0, -1, 0, "minecraft:lava"), 0)]:
        sim = Simulation(floorOffset=4, liquid=[spec], stopStatus="find_floor_paused", cuts=[], **FF)
        assert sim.start()[0] == "TEST_END"
        r = sim.results()
        assert not r["violations"], r["violations"]
        assert f"liquid below at depth {depth}" in r["last"]["detail"], r["last"]["detail"]
        assert (r["x"], r["y"], r["z"]) == (0, -depth, 0) and r["minedItems"] == 0
        # Still paused on reboot, without moving.
        moves = r["moves"]
        assert sim.command(startup=True)[0] == "TEST_END"
        assert sim.results()["moves"] == moves
        sim.g.clear_liquid()
        sim.g.OPTIONS.stopStatus = ""
        assert sim.command(startup=True)[0] == "TEST_END"
        check_floor(sim.results(), "after liquid", 5, shift=4)


@test
def find_floor_pauses_on_protected_block():
    sim = Simulation(floorOffset=4, atm=[(0, -3, 0)], stopStatus="find_floor_paused", cuts=[], **FF)
    assert sim.start()[0] == "TEST_END"
    r = sim.results()
    assert "protected block below at depth 2: allthemodium" in r["last"]["detail"], r["last"]["detail"]
    assert (r["x"], r["y"], r["z"]) == (0, -2, 0)
    assert r["atmDug"] == 0 and r["minedItems"] == 0 and not r["violations"]
    assert r["last"]["job"]["layer"] == 0


@test
def find_floor_pauses_on_uncertain_inspection():
    for err, text in [("Unexpected inspect failure", "uncertain inspection result below at depth 0"),
                      ("throw", "cannot inspect below at depth 0")]:
        sim = Simulation(floorOffset=2, inspectError=err, stopStatus="find_floor_paused", cuts=[], **FF)
        assert sim.start()[0] == "TEST_END"
        r = sim.results()
        assert text in r["last"]["detail"], r["last"]["detail"]
        assert r["moves"] == 0 and (r["x"], r["y"], r["z"]) == (0, 0, 0)
        sim.g.OPTIONS.inspectError = None
        sim.g.OPTIONS.stopStatus = ""
        assert sim.command(startup=True)[0] == "TEST_END"
        check_floor(sim.results(), "after inspect error", 3, shift=2)


@test
def find_floor_turtle_and_movement_obstruction():
    # Another turtle appears in the column: 60 s guard, no attack or dig.
    r = run(floorOffset=4, arriveAfterInspect="down", **FF)
    check_turtle_wait(r, "down")
    assert r["attacks"] == 0
    check_floor(r, "turtle in column", 5, shift=4)
    # A turtle blocks the actual move.
    r = run(floorOffset=4, arriveOnMove="down", **FF)
    check_turtle_wait(r, "down")
    check_floor(r, "turtle on move", 5, shift=4)
    # Failed moves are retried, never taken as the floor or as completion.
    r = run(floorOffset=6, failEvery=3, **FF)
    assert "blocked" in r["statuses"]
    check_floor(r, "failed moves", 7, shift=6)


@test
def find_floor_depth_limit_returns_home_and_stops():
    sim = Simulation(floorOffset=20, maxFind=10, cuts=[], **FF)
    sim.start()
    r = sim.results()
    assert r["last"]["status"] == "error", r["last"]
    assert "10-block search limit" in r["last"]["detail"], r["last"]["detail"]
    assert (r["x"], r["y"], r["z"], r["heading"]) == (0, 0, 0, 0)
    assert r["minY"] == -10 and r["moves"] == 20 and r["minedItems"] == 0
    assert not r["violations"] and "returning_home" in r["statuses"]
    sim.command(startup=True)
    r2 = sim.results()
    assert r2["moves"] == 20 and r2["last"]["status"] == "error"
    sim.command("status")
    assert any("Find floor: max depth 10" in str(p) for p in sim.results()["printed"])


def recover_floor(sim, count, first, shift):
    outcome = sim.start()
    manual = []
    for _ in range(count):
        assert outcome[0] == "POWER_CUT", (outcome, sim.results()["printed"][-6:])
        outcome = sim.command(startup=True)
        r = sim.results()
        if r["last"]["status"] == "recovery_required":
            seq, choice = sim.g.manual_choice()
            manual.append(choice)
            outcome = sim.command("resolve", str(seq), choice)
    assert outcome[0] == "TEST_END", (outcome, sim.results()["printed"][-6:])
    return check_floor(sim.results(), "restarted find-floor", first, shift), manual


@test
def find_floor_interrupted_descent_resumes_same_search():
    phase = ":finding_start_depth"
    cuts = [c + phase for c in [
        "before_move_down", "after_move_down", "before_action_write", "during_action_write",
        "after_action_write", "before_action_publish", "after_action_publish",
        "before_state_write", "during_state_write", "after_state_write",
        "before_state_publish", "after_state_publish", "before_action_clear", "phase"]]
    sim = Simulation(floorOffset=20, cuts=cuts, **FF)
    r, manual = recover_floor(sim, len(cuts), 21, 20)
    assert r["cutCount"] == len(cuts)
    assert r["prompts"] == 1  # auto/resume used the saved option
    # Every committed step was counted exactly once: 20 down, then mining.
    assert r["firstDigY"] == -21


@test
def find_floor_interrupted_turns_and_search_service_trip():
    # The search itself never turns (vertical moves; an empty-cargo service
    # trip does not turn either), so cover the turns on both sides of it:
    # initial base checks before the search, and the first floor-layer turn
    # right after landing; plus moves on the search's fuel trip.
    cuts = ["after_turn:starting",
            "after_move_down:finding_start_depth",
            "after_move:returning_to_refuel", "after_move:resuming",
            "before_turn:mining", "after_turn:mining"]
    sim = Simulation(floorOffset=100, fuel=200, fuelStock=0, refillAt=100, cuts=cuts, **FF)
    r, manual = recover_floor(sim, len(cuts), 101, 100)
    assert r["cutCount"] == len(cuts)
    assert "before" in manual and "after" in manual, manual
    i = r["statuses"].index("returning_to_refuel")
    assert i < r["statuses"].index("mining")
    assert r["resumeChecks"] >= 1 and r["resumeFails"] == 0


@test
def find_floor_argument_parsing_and_preflight():
    def detail(sim):
        r = sim.results()
        last = r.get("last")
        return str(r["printed"][-1] if r["printed"] else "") + " | " + str(last["detail"] if last else "")

    for args, name, h in [(("3", "--find-floor"), "Test Turtle", None),
                          (("3", "Mining Quarry 03", "--find-floor"), "Mining Quarry 03", None),
                          (("--find-floor", "3", "Mining Quarry 03", "east"), "Mining Quarry 03", 1),
                          (("3", "Mining Quarry 03", "east", "--find-floor"), "Mining Quarry 03", 1)]:
        sim = Simulation(gps=True, cuts=["after_state_publish"], **FF)
        assert sim.command(*args)[0] == "POWER_CUT", (args, detail(sim))
        job = sim.g.latest_record()["job"]
        assert job["chunks"] == 3 and job["name"] == name and job["findFloor"]["maxDepth"] == 384
        assert (job["anchor"]["h"] if job["anchor"] else None) == h
        assert sim.results()["prompts"] == 1 and sim.results()["moves"] == 0

    # Plain start: no prompt, no option saved.
    sim = Simulation(cuts=["after_state_publish"])
    assert sim.command("3", "Mining Quarry 03")[0] == "POWER_CUT"
    assert sim.g.latest_record()["job"]["findFloor"] is None and sim.results()["prompts"] == 0

    # Errors before anything is saved.
    for args, expected in [(("3", "--find-flor"), "Unknown option --find-flor"),
                           (("3", "--find-floor", "--find-floor"), "more than once"),
                           (("--find-floor",), "only applies when starting a new job"),
                           (("3", "Name", "up", "--find-floor"), "Invalid quarry size"),
                           (("0", "--find-floor"), "Invalid quarry size")]:
        sim = Simulation(cuts=[], answer="yes")
        sim.command(*args)
        assert expected in detail(sim), (args, detail(sim))
        assert dict(sim.g.filesystem_snapshot().items()) == {} or not sim.g.latest_record()
        assert sim.results()["prompts"] == 0 and sim.results()["moves"] == 0
    sim = Simulation(cuts=[], answer="no")
    sim.command("3", "--find-floor")
    assert "not confirmed" in detail(sim) and not sim.g.latest_record()
    assert sim.results()["prompts"] == 1 and sim.results()["moves"] == 0

    # With a saved job: no mode may archive, replace or reinterpret it.
    sim = Simulation(gps=True, cuts=["after_state_publish", "after_state_publish"])
    assert sim.start()[0] == "POWER_CUT"
    saved = dict(sim.g.filesystem_snapshot().items())
    sim.g.OPTIONS.answer = "yes"
    for args, expected in [(("3", "--find-floor"), "A saved quarry exists"),
                           (("resume", "--find-floor"), "only applies"),
                           (("auto", "--find-floor"), "only applies"),
                           (("status", "--find-floor"), "only applies"),
                           (("archive", "--find-floor"), "only applies"),
                           (("resolve", "1", "after", "--find-floor"), "only applies"),
                           (("migrate-shared", "--find-floor"), "only applies"),
                           (("new", "--find-floor"), "Usage: chunk_dig new"),
                           (("new", "2", "a", "east", "x", "--find-floor"), "Usage: chunk_dig new"),
                           (("new", "2", "--find-floor", "--bogus"), "Unknown option --bogus"),
                           (("new", "65", "--find-floor"), "Invalid quarry size")]:
        sim.command(*args)
        assert expected in detail(sim), (args, detail(sim))
        assert dict(sim.g.filesystem_snapshot().items()) == saved, args
        assert sim.results()["prompts"] == 0
    sim.g.OPTIONS.answer = "nope"
    sim.command("new", "3", "Mining Quarry 03", "east", "--find-floor")
    assert "not confirmed" in detail(sim)
    assert dict(sim.g.filesystem_snapshot().items()) == saved
    assert sim.results()["prompts"] == 1
    sim.g.OPTIONS.answer = "yes"
    sim.command("new", "3", "Mining Quarry 03", "east", "--find-floor")
    r = sim.results()
    assert any("Archived quarry job to " + ARCHIVE + "01" == str(p) for p in r["printed"]), r["printed"][-5:]
    job = sim.g.latest_record()["job"]
    assert job["findFloor"]["maxDepth"] == 384 and job["name"] == "Mining Quarry 03" and job["anchor"]["h"] == 1

    # Fuel-limit preflight for new runs before the prompt.
    sim = Simulation(limit=100, cuts=[], answer="yes")
    sim.command("new", "2", "--find-floor")
    assert "fuel limit is 100" in detail(sim) and sim.results()["prompts"] == 0


@test
def existing_job_without_find_floor_resumes_unchanged():
    sim = Simulation(cuts=["after_move:mining", "after_state_publish:mining"], answer="yes")
    r, manual = recover(sim, 2)
    assert r["last"]["job"]["findFloor"] is None and r["last"]["job"]["firstLayer"] is None
    assert r["prompts"] == 0 and "finding_start_depth" not in r["statuses"]


def test_dashboard():
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.execute(r'''
        local clock, event, cursor, writes = 0, 0, 1, 0
        local lines = {}
        colors = {cyan=1, gray=2, white=3, yellow=4, lime=5, orange=6,
            lightBlue=7, black=8, red=9, magenta=10, green=11}
        keys = {right=1, left=2}
        local monitor = {
            getSize = function() return 90, 30 end,
            setTextScale = function() end, setCursorBlink = function() end,
            setBackgroundColor = function() end, setTextColor = function() end,
            setCursorPos = function(x, y) cursor = y end,
            write = function(t) lines[cursor] = t; writes = writes + 1 end,
        }
        peripheral = {find = function(kind)
            if kind == "modem" then return {} end
            return monitor
        end, getName = function() return "right" end}
        rednet = {open = function() end, host = function() end}
        os.getComputerLabel = function() return "Test Dash" end
        os.clock = function() return clock end
        os.startTimer = function() return 1 end
        local function pkt(id, st, gpsMoved)
            return {type="quarry", version=1, name="Turtle " .. id, status=st,
                detail="no empty cargo slot", fuel=1000, fuelLimit=20000,
                reserve=57, fuelType="minecraft:coal_block",
                job={chunks=1, side=16, area=256, layer=3, layerCleared=128,
                    layerBlocked=2, cells=640, trips=4},
                inventory={usedSlots=12, totalSlots=16, percent=75, items=400},
                location={relative={x=4, y=-3, z=7}, heading=1,
                    gps={x=100, y=60, z=-20, age=12, moved=gpsMoved}}}
        end
        os.pullEvent = function()
            event = event + 1
            if event == 1 then
                return "rednet_message", 1, pkt(1, "returning_to_unload", true), "turtle_quarry_v1"
            elseif event == 2 then
                return "rednet_message", 2, pkt(2, "waiting_fuel", false), "turtle_quarry_v1"
            elseif event == 3 then
                local all = table.concat(lines, "\n")
                assert(all:find("2 turtles"), all)
                assert(all:find("#1 Turtle 1") and all:find("#2 Turtle 2"))
                assert(all:find("RETURNING TO UNLOAD"), all)
                assert(all:find("WAITING FUEL"), all)
                assert(all:find("12/16"), all)
                assert(all:find("reserve 57"), all)
                assert(all:find("facing right"), all)
                assert(all:find("layer 3"), all)
                assert(all:find("STALE"), "moved GPS fix not marked stale")
                assert(all:find("no empty cargo slot"), all)
                clock = 20
                return "timer", 1
            elseif event == 4 then
                assert(table.concat(lines, "\n"):find("OFFLINE"))
                SAVED_WRITES = writes
                return "timer", 1
            elseif event == 5 then
                assert(writes == SAVED_WRITES, "unchanged frame was redrawn")
                local p=pkt(1,"recovery_required")
                p.location={uncertain=true}
                return "rednet_message",1,p,"turtle_quarry_v1"
            elseif event == 6 then
                local all=table.concat(lines,"\n")
                assert(all:find("RECOVERY REQUIRED",1,true),all)
                assert(all:find("Position / heading not verified",1,true),all)
                return "rednet_message",1,pkt(1,"recovering"),"turtle_quarry_v1"
            elseif event == 7 then
                assert(table.concat(lines,"\n"):find("RECOVERING"))
                return "rednet_message",1,pkt(1,"resumed"),"turtle_quarry_v1"
            elseif event == 8 then
                assert(table.concat(lines,"\n"):find("RESUMED"))
                local p=pkt(1,"waiting_turtle")
                p.detail="up blocked by computercraft:turtle_normal"
                return "rednet_message",1,p,"turtle_quarry_v1"
            elseif event == 9 then
                local all=table.concat(lines,"\n")
                assert(all:find("WAITING TURTLE") and all:find("up blocked by",1,true),all)
                local p=pkt(1,"waiting_swarm")
                p.swarm={quarryId="pit-01",assignmentId=7,area="100,70,200 +3 cells",
                    waitingReason="coordinator_unreachable"}
                return "rednet_message",1,p,"turtle_quarry_v1"
            end
            local all=table.concat(lines,"\n")
            assert(all:find("Swarm: pit-01 | #7 | 100,70,200",1,true)
                and all:find("coordinator_unreachable",1,true),all)
            error("TEST_END")
        end
    ''')
    try:
        lua.execute((ROOT / "turtle_wireless_dash.lua").read_text())
    except Exception as error:
        if "TEST_END" not in str(error):
            raise


def main():
    for path in sorted(ROOT.glob("*.lua")):
        LuaRuntime().execute("function syntax_check(...) " + path.read_text() + " end")
        print("PASS syntax", path.name)
    failed = 0
    for fn in TESTS:
        try:
            fn()
            print("PASS", fn.__name__)
        except AssertionError as e:
            failed += 1
            print("FAIL", fn.__name__, e)
    try:
        test_dashboard()
        print("PASS dashboard")
    except Exception as e:
        failed += 1
        print("FAIL dashboard", e)
    if failed:
        raise SystemExit("%d test(s) failed" % failed)


if __name__ == "__main__":
    main()
