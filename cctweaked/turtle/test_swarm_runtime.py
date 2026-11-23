"""Offline integration of the real Lua programs using simulated CC APIs."""
import unittest
from pathlib import Path

try:
    from lupa.lua52 import LuaRuntime
except ImportError:
    from lupa import LuaRuntime


HARNESS = r'''
printed={}
FREE=1000000
local clock, jobs, inbox, files, dirs, robots, world, packets = 0, {}, {}, {}, {}, {}, {}, {}
local cuts, events = {}, {}
local inventories,docks,hosts={},{},{}
local cutPush,loseFinish,duplicateService,loseKind
-- Find-floor fixtures: the answer typed at a prompt, workers running an older
-- script (no capability field), grants the coordinator sent, and inspect
-- results to fake at a cell ({present, detail} or "error").
READ_ANSWER=nil
stripCaps,sentGrants,inspectOverride,prompts={},{},{},0
local COORD=99
local function key(x,y,z) return x..","..y..","..z end
local function clone(x)
    if type(x)~="table" then return x end
    local t={}; for k,v in pairs(x) do t[k]=clone(v) end; return t
end
local function encode(x)
    if type(x)=="string" then return ("%q"):format(x) end
    if type(x)~="table" then return tostring(x) end
    local t={}
    for k,v in pairs(x) do t[#t+1]="["..encode(k).."]="..encode(v) end
    return "{"..table.concat(t,",").."}"
end
local function decode(x) return assert(load("return "..x,"test fixture","t",{}))() end
local function tick() coroutine.yield(clock+0.05) end
local v={[0]={0,-1},{1,0},{0,1},{-1,0}}
local function target(r,suffix)
    if suffix=="Up" then return key(r.x,r.y+1,r.z),r.x,r.y+1,r.z end
    if suffix=="Down" then return key(r.x,r.y-1,r.z),r.x,r.y-1,r.z end
    local d=v[r.h]
    return key(r.x+d[1],r.y,r.z+d[2]),r.x+d[1],r.y,r.z+d[2]
end
local function at(p,exclude)
    for id,r in pairs(robots) do if id~=exclude and key(r.x,r.y,r.z)==p then return true end end
end
local function env(id,program)
    local f,d,r=files[id],dirs[id],robots[id]
    local e=setmetatable({},{__index=_G})
    e._G=e
    e.fs={
        combine=function(a,b) return (a=="/" and "" or a).."/"..b end,
        getDir=function() return "/" end,
        getFreeSpace=function() return FREE end,
        exists=function(p) return f[p]~=nil or d[p]~=nil end,
        isDir=function(p) return d[p]~=nil end,
        makeDir=function(p) d[p]=true end,
        delete=function(p)
            f[p],d[p]=nil,nil
            for a in pairs(f) do if a:sub(1,#p+1)==p.."/" then f[a]=nil end end
        end,
        move=function(a,b) assert(f[a] and not f[b]); f[b],f[a]=f[a],nil end,
        list=function(p)
            local t={}
            for a in pairs(f) do
                if a:sub(1,#p+1)==p.."/" then t[#t+1]=a:sub(#p+2) end
            end
            return t
        end,
        open=function(p,mode)
            if mode=="r" and not f[p] then return nil,"file not found: "..p end
            return {readAll=function() return f[p] end,write=function(s) f[p]=s end,close=function() end}
        end
    }
    e.shell={getRunningProgram=function() return program end}
    e.loadfile=function(p) return load(assert(SOURCES[p],p),p,"t",e) end
    e.textutils={serialize=encode,unserialize=decode,unserializeJSON=decode}
    e.os={clock=function() return clock end,getComputerLabel=function() return "Test "..id end,
        getComputerID=function() return id end}
    e.sleep=function(n) coroutine.yield(clock+n) end
    e.print=function(...) printed[#printed+1]=table.concat({...}," ") end
    e.write=function(text) printed[#printed+1]=text end
    e.read=function() prompts=prompts+1; return READ_ANSWER end
    e.peripheral={find=function() return {isWireless=function() return true end} end,
        getName=function() return "right" end,
        hasType=function(side,kind)
            if not r or kind~="inventory" then return false end
            if side=="back" then
                local d=v[(r.h+2)%4]
                return inventories[key(r.x+d[1],r.y,r.z+d[2])]~=nil
            end
            return inventories[target(r,side=="top" and "Up" or "")]~=nil
        end,
        wrap=function(side)
            local dock=r and side=="top" and docks[target(r,"Up")]
            if not dock or not dock.online then return end
            return {
                isWireless=function() return false end,
                getNameLocal=function() return "turtle_"..id end,
                getNamesRemote=function() return {"keepalive","shared_storage",dock.ambiguous and "other_storage" or nil} end,
                getMethodsRemote=function(name)
                    if name=="keepalive" then return {"turnOn"} end
                    return {"list","getItemDetail","pushItems"}
                end,
                callRemote=function(name,method,a,from,n,into)
                    assert(name=="shared_storage")
                    local inv=dock.storage
                    if method=="list" then return clone(inv.items) end
                    if method=="getItemDetail" then return clone(inv.items[a]) end
                    assert(method=="pushItems" and a=="turtle_"..id and n==1 and not r.items[into])
                    local d=assert(inv.items[from])
                    assert(d.name=="minecraft:coal_block","attempted extraction from a cargo slot")
                    inv.attempts=inv.attempts or {}; inv.attempts[#inv.attempts+1]=from
                    if inv.blocked and inv.blocked[from] then return 0 end
                    d.count=d.count-1
                    r.items[into]={name=inv.wrongItem or d.name,count=1}
                    if d.count==0 then inv.items[from]=nil end
                    inv.taken=(inv.taken or 0)+1
                    if inv.fullWhenCoal and d.count==0 then inv.full=false end
                    if cutPush==id then cutPush=nil; coroutine.yield(math.huge,false,"cut") end
                    tick(); return 1
                end
            }
        end}
    e.rednet={
        open=function() end,
        host=function(protocol,name) hosts[#hosts+1]={id=id,protocol=protocol,name=name} end,
        lookup=function(protocol)
            local found,seen={},{}
            for _,h in ipairs(hosts) do
                if h.protocol==protocol and jobs[h.id] and not seen[h.id] then
                    seen[h.id]=true; found[#found+1]=h.id
                end
            end
            return table.unpack(found)
        end,
        send=function(dest,msg,protocol)
            if stripCaps[id] then msg=clone(msg); msg.caps=nil end
            if id==COORD and type(msg.result)=="table" and msg.result.grant then
                local g=clone(msg.result.grant); g.to=dest
                local last
                for _,old in ipairs(sentGrants) do if old.id==g.id then last=old end end
                if not last then sentGrants[#sentGrants+1]=g end -- replies and syncs repeat grants
            end
            if loseFinish==dest and msg.kind=="finish" and id==COORD then
                loseFinish=nil; return true
            end
            if loseKind and msg.kind==loseKind and id==COORD then
                loseKind=nil; return true
            end
            local pending=inbox[dest]
            pending[#pending+1]={sender=id,msg=clone(msg),protocol=protocol}
            if id==duplicateService and msg.kind=="service" then
                pending[#pending+1]=clone(pending[#pending]); duplicateService=nil
            end
            if jobs[dest] and jobs[dest].listening then jobs[dest].wake=clock end
            return true
        end,
        receive=function(protocol,timeout)
            local due=timeout and clock+timeout or math.huge
            while true do
                local m=table.remove(inbox[id],1)
                if m and m.protocol==protocol then return m.sender,m.msg,m.protocol end
                if clock>=due then return end
                if not m then coroutine.yield(due,true) end
            end
        end,
        broadcast=function(msg)
            packets[#packets+1]={time=clock,id=id,msg=clone(msg)}
        end
    }
    if r then
        e.gps={locate=function() return r.x,r.y,r.z end}
        e.turtle={
            getFuelLevel=function() return r.fuel end,
            getFuelLimit=function() return r.fuel=="unlimited" and "unlimited" or (r.cap or 1000) end,
            getItemCount=function(i)
                local d=r.items[i or r.slot]; return d and d.count or 0
            end,
            getItemDetail=function(i) return clone(r.items[i or r.slot]) end,
            getItemSpace=function(i) return 64-(r.items[i] and r.items[i].count or 0) end,
            select=function(i) r.slot=i; return true end,
            transferTo=function(i)
                local a,b=r.items[i],r.items[r.slot]
                if not a or not b or a.name~=b.name then return false end
                local n=math.min(64-a.count,b.count)
                a.count,b.count=a.count+n,b.count-n
                if b.count==0 then r.items[r.slot]=nil end
                tick(); return n>0
            end,
            drop=function()
                local inv=assert(inventories[target(r,"")])
                if inv.full then return false,"No space for items" end
                local d=assert(r.items[r.slot])
                local n=math.min(inv.partial or d.count,d.count)
                local i=1; while inv.items[i] do i=i+1 end
                inv.items[i]={name=d.name,count=n}
                d.count=d.count-n
                if d.count==0 then r.items[r.slot]=nil end
                tick(); return true
            end,
            suckUp=function() error("indiscriminate extraction must not be used") end,
            refuel=function(n)
                local d=r.items[r.slot]
                local value=d and ({["minecraft:coal_block"]=800,["minecraft:coal"]=80,["minecraft:charcoal"]=80})[d.name]
                if not value then return false end
                d.count=d.count-n; r.fuel=math.min(r.cap or 1000,r.fuel+value*n)
                events[#events+1]={op="burn",id=id,name=d.name}
                if d.count==0 then r.items[r.slot]=nil end
                tick(); return true
            end,
            turnLeft=function() r.h=(r.h+3)%4; r.turns=r.turns+1; tick(); return true end,
            turnRight=function() r.h=(r.h+1)%4; r.turns=r.turns+1; tick(); return true end
        }
        for _,suffix in ipairs({"","Up","Down"}) do
            e.turtle["inspect"..suffix]=function()
                local p=target(r,suffix)
                if at(p,id) then return true,{name="computercraft:turtle_advanced"} end
                local fake=inspectOverride[p]
                if fake=="error" then error("inspect failed") end
                if fake then return fake[1],clone(fake[2]) end
                if world[p] then return true,{name=world[p]} end
                return false,"No block to inspect"
            end
            e.turtle["dig"..suffix]=function()
                local p=target(r,suffix)
                assert(not at(p,id),"attempted to dig another turtle")
                if not world[p] then return false end
                world[p]=nil; r.digs=r.digs+1; events[#events+1]={op="dig",id=id,p=p}; tick()
                return true
            end
            e.turtle[suffix=="" and "forward" or suffix:lower()]=function()
                local p,x,y,z=target(r,suffix)
                if world[p] or at(p,id) then return false end
                r.x,r.y,r.z=x,y,z
                if r.fuel~="unlimited" then r.fuel=r.fuel-1; assert(r.fuel>=0) end
                r.moves=r.moves+1; events[#events+1]={op="move",id=id,p=p}
                if cuts[id]==p then cuts[id]=nil; coroutine.yield(math.huge,false,"cut") end
                tick(); return true
            end
        end
    end
    return e
end
local function launch(id,program,...)
    local e=env(id,program)
    local fn=assert(load(SOURCES[program],program,"t",e))
    local co=coroutine.create(fn)
    jobs[id]={co=co,args={...},wake=clock}
end
local function drive(untilFn,limit)
    for _=1,limit or 30000 do
        if untilFn() then return end
        local id,nextJob
        for a,j in pairs(jobs) do
            if j.wake<math.huge and (not nextJob or j.wake<nextJob.wake
                or (j.wake==nextJob.wake and a<id)) then id,nextJob=a,j end
        end
        assert(nextJob,"simulation stalled")
        clock=math.max(clock,nextJob.wake)
        local ok,wake,listening,cut=coroutine.resume(nextJob.co,table.unpack(nextJob.args or {}))
        assert(ok,tostring(id)..": "..tostring(wake))
        nextJob.args=nil
        if coroutine.status(nextJob.co)=="dead" then jobs[id]=nil
        else nextJob.wake,nextJob.listening,nextJob.cut=wake,listening,cut end
    end
    error("simulation did not reach expected outcome")
end
local worker="/chunk_dig_swarm.lua"
local coordinator="/swarm_coordinator.lua"
local function ledger(id,dir)
    local latest,n=nil,0
    for p,data in pairs(files[id]) do
        local g=tonumber(p:match("^/"..dir.."/state%-(%d+)$"))
        if g and g>n then latest,n=data,g end
    end
    return latest and decode(assert(latest:match("\n(.*)$")))
end
local function snapshot(id) return ledger(id,"%.chunk_dig_swarm") end
local Queue=load(SOURCES["/swarm_patch_queue.lua"],"queue","t",_ENV)()
local function queue()
    local raw=ledger(COORD,"%.chunk_dig_swarm_coordinator")
    return raw and Queue.unpack(raw)
end
-- True once every chunk of layer y is mined or blocked.
local function layerDone(s,y)
    for _,e in ipairs(s.layers[y]) do if e:find("u",1,true) then return false end end
    return true
end
local function setup(stage,work,station,approach)
    local c={quarryId="test",manifestId="immutable",dimension="overworld",staging=stage,
        clearApproach=approach or stage,work=work,patchSize=1,margin=1,allowAnyWorker=true,station=station}
    files[COORD],dirs[COORD],inbox[COORD]={["/swarm_coordinator.json"]=encode(c)},{},{}
    for _,p in ipairs(work) do world[p]="minecraft:stone" end
    launch(COORD,coordinator,"init")
    drive(function() return jobs[COORD]==nil end)
    launch(COORD,coordinator,"run")
end
local function robot(id,x,y,z,off,shared)
    robots[id]={x=x,y=y,z=z,h=0,fuel=id==2 and "unlimited" or 100,digs=0,moves=0,turns=0,items={},slot=1}
    local c={quarryId="test",manifestId="immutable",dimension="overworld",
        staging=key(x,y,z),facing="north",coordinator=COORD,sharedStation=shared}
    files[id],dirs[id],inbox[id]={["/chunk_dig_swarm.json"]=encode(c)},{},{}
    if not off then launch(id,worker,"start") end
end
local function finished(p)
    local s=queue()
    for _,coord in ipairs(p) do if s.work[coord]~="clear" then return false end end
    return next(s.active)==nil
end

function late_join_and_reboot()
    local a,b="0,-1,0","1,-1,0"
    setup({"0,0,0","1,0,0"},{a,b})
    robot(1,0,0,0)
    cuts[1]=a
    drive(function() return jobs[1] and jobs[1].cut end)
    local snap=snapshot(1)
    assert(snap.motion.to==a and queue().active[1].id==snap.grant.id)
    robot(2,1,0,0)
    launch(COORD,coordinator,"run") -- discard program memory, retain files
    drive(function() return queue().work[b]=="clear" end)
    assert(queue().active[1].id==snap.grant.id and not world[b])
    inbox[1]={}
    launch(1,worker,"resume")
    drive(function() return finished({a,b}) end)
    assert(robots[1].moves==2 and robots[1].digs==1)
    assert(robots[2].moves==2 and robots[2].digs==1)
    assert(robots[1].y==0 and robots[2].y==0)
end

function turtle_waits_without_advancing(dy,dz,dir)
    local a=key(0,dy,dz)
    setup({"0,0,0"},{a})
    robot(1,0,0,0)
    robot(2,0,dy,dz,true)
    world[a]=nil
    drive(function()
        for _,p in ipairs(packets) do
            if p.msg.status=="waiting_turtle" and p.msg.swarm.waitingReason=="turtle_"..dir then return true end
        end
    end)
    local start=clock
    local before=snapshot(1)
    drive(function() return clock>=start+65 end)
    assert(robots[1].moves==0 and robots[1].turns==0 and robots[1].digs==0)
    assert(snapshot(1).seq==before.seq and not snapshot(1).motion and not snapshot(1).outcomes[a])
    robots[2]=nil
    drive(function() return finished({a}) end)
    assert(clock>=start+120 and robots[1].moves==2)
end

function reboot_without_coordinator_holds_position()
    local a="0,-1,0"
    setup({"0,0,0"},{a})
    robot(1,0,0,0)
    cuts[1]=a
    drive(function() return jobs[1] and jobs[1].cut end)
    jobs[COORD]=nil
    inbox[1]={}
    launch(1,worker,"resume")
    local start=clock
    drive(function() return clock>start+11 end)
    assert(robots[1].y==-1 and robots[1].moves==1 and queue().active[1])
    launch(COORD,coordinator,"run")
    drive(function() return finished({a}) end)
end

function transit_does_not_redig_verified_cells()
    local upper,lower="0,-1,0","0,-2,0"
    setup({"0,0,0"},{upper,lower})
    robot(1,0,0,0)
    drive(function() return finished({upper,lower}) end)
    assert(robots[1].digs==2 and robots[1].moves==6)
    local dug={}
    for _,e in ipairs(events) do
        if e.op=="dig" then assert(not dug[e.p]); dug[e.p]=true end
    end
    assert(dug[upper] and dug[lower] and robots[1].y==0)
end

local function stationFixture()
    local a,b,hub,bay="0,0,0","2,0,0","1,0,0","1,0,1"
    local out,top="1,0,2","1,1,1"
    local work={"0,-1,0","2,-1,0"}
    setup({a,b},work,{bay=bay,facing="south",fuelTarget=900,
        routes={[a]={a,hub,bay},[b]={b,hub,bay}}},{a,b,hub,bay})
    world[out],world[top]="minecraft:barrel","computercraft:wired_modem_full"
    inventories[out]={items={[1]={name="minecraft:stone",count=8},[5]={name="minecraft:coal_block",count=4}}}
    docks[top]={online=true,storage=inventories[out]}
    robot(1,0,0,0,true,true)
    robot(2,2,0,0,true,true)
    for _,id in ipairs({1,2}) do
        robots[id].fuel=150
        robots[id].items[16]={name="minecraft:cobblestone",count=id}
    end
    return work,bay,hub,inventories[out],docks[top]
end

local function stock(inv,name)
    local n=0
    for _,d in pairs(inv.items) do if d.name==name then n=n+d.count end end
    return n
end

function station_contention_and_recovery()
    local work,bay,hub,out=stationFixture()
    cutPush,duplicateService=1,1
    launch(1,worker,"start")
    launch(2,worker,"start")
    drive(function() return jobs[1].cut and queue().replay[2] and queue().replay[2].reason=="station_busy" end)
    local g=queue().active[1]
    assert(g.station and #g.cells==0 and at(bay) and robots[2].moves==0)
    assert(snapshot(1).stationFuelSlot and out.taken==1 and stock(out,"minecraft:cobblestone")==1)
    jobs[COORD],inbox[COORD]=nil,{}
    launch(1,worker,"resume")
    local begin=clock
    drive(function() return clock>begin+12 end)
    assert(queue().active[1].id==g.id and out.taken==1 and robots[2].moves==0)
    launch(COORD,coordinator,"run")
    loseFinish=1
    drive(function() return finished(work) and not snapshot(1).grant and not snapshot(2).grant end)
    assert(stock(out,"minecraft:cobblestone")==3 and stock(out,"minecraft:stone")==8
        and out.taken==2 and robots[1].fuel>=900 and robots[2].fuel>=900)
    local bayMoves={}
    for _,e in ipairs(events) do
        if e.op=="move" and e.p==bay then bayMoves[#bayMoves+1]=e.id end
    end
    assert(#bayMoves==2 and bayMoves[1]==1 and bayMoves[2]==2)
end

local function saw(id,reason)
    for _,p in ipairs(packets) do if p.id==id and p.msg.swarm.waitingReason==reason then return true end end
end

function station_waits_for_supplies_and_clear_route()
    local work,bay,hub,out,dock=stationFixture()
    local coal=out.items[5]
    out.items[5]=nil
    out.full=true
    robot(3,1,0,0,true)
    launch(1,worker,"start")
    drive(function() return saw(1,"turtle_front") end)
    local start=clock
    drive(function() return clock>start+62 end)
    assert(robots[1].moves==0 and robots[1].digs==0 and queue().active[1].station)
    robots[3]=nil
    drive(function() return saw(1,"station_output_full") end)
    assert(at(bay) and robots[1].items[16].count==1 and not out.taken)
    out.full=false
    dock.online=false
    drive(function() return saw(1,"station_dock_missing") end)
    assert(stock(out,"minecraft:cobblestone")==1 and not out.taken)
    dock.online=true; dock.ambiguous=true
    drive(function() return saw(1,"station_dock_ambiguous") end)
    dock.ambiguous=false
    drive(function() return saw(1,"station_fuel_empty") end)
    assert(at(bay) and stock(out,"minecraft:stone")==8 and not out.taken and queue().active[1].station)
    out.items[5]=coal
    drive(function() return queue().work[work[1]]=="clear" and not queue().active[1] end)
    assert(out.taken==1 and not at(bay) and robots[1].h==0)
end

function station_requires_round_trip_fuel()
    local _,bay,_,out=stationFixture()
    robots[1].fuel=4
    launch(1,worker,"start")
    drive(function() return saw(1,"station_fuel_reserve") end)
    assert(robots[1].moves==0 and not queue().active[1] and not at(bay) and not out.taken)
    robots[1].fuel=150
    drive(function() return out.taken==1 end)
end

function station_frees_space_with_selective_fuel()
    local work,_,_,out=stationFixture()
    out.full,out.fullWhenCoal,out.partial=true,true,1
    out.items[6]={name="minecraft:coal_block",count=1}
    out.items[7]={name="minecraft:coal_block",count=1}
    out.blocked={[6]=true}
    for i=1,16 do robots[1].items[i]={name="minecraft:cobblestone",count=2} end
    launch(1,worker,"start")
    drive(function() return queue().work[work[1]]=="clear" and not queue().active[1] end)
    assert(out.taken==1 and #out.attempts==2 and out.attempts[1]==6 and out.attempts[2]==7)
    assert(stock(out,"minecraft:cobblestone")==32 and stock(out,"minecraft:stone")==8)
    assert(robots[1].slot==1 and robots[1].fuel>=900)
end

function station_prefers_carried_coal_blocks_and_unloads_surplus()
    local work,_,_,out=stationFixture()
    robots[1].items[1]={name="minecraft:coal",count=3}
    robots[1].items[15]={name="minecraft:coal_block",count=2}
    launch(1,worker,"start")
    drive(function() return queue().work[work[1]]=="clear" and not queue().active[1] end)
    local burns=0
    for _,e in ipairs(events) do
        if e.op=="burn" then assert(e.name=="minecraft:coal_block"); burns=burns+1 end
    end
    assert(burns==1 and not out.taken)
    assert(stock(out,"minecraft:coal")==3 and stock(out,"minecraft:coal_block")==5)
end

function station_stops_on_unexpected_delivery()
    local _,bay,_,out=stationFixture()
    out.wrongItem="minecraft:granite"
    launch(1,worker,"start")
    local ok,why=pcall(drive,function() return false end)
    assert(not ok and tostring(why):find("Unexpected item in station fuel slot",1,true),tostring(why))
    local slot=snapshot(1).stationFuelSlot
    assert(at(bay) and slot and robots[1].items[slot].name=="minecraft:granite" and queue().active[1].station)
    assert(out.taken==1 and robots[1].fuel<150 and stock(out,"minecraft:granite")==0)
end

-- Zero-config fixture: bay 0,0,0; the first turtle faces north, so the quarry
-- is x=0..16n-1, z=-(16n-1)..0 below the bay. Barrel behind (south), wired dock above.
local BAY,BARREL,DOCK="0,0,0","0,0,1","0,1,0"
local function autoFixture(bottom,chunks,...)
    local w=16*(chunks or 1)
    files[COORD],dirs[COORD],inbox[COORD]={},{},{}
    launch(COORD,coordinator,...)
    drive(function() return #hosts>0 end)
    world[BARREL],world[DOCK]="minecraft:barrel","computercraft:wired_modem_full"
    inventories[BARREL]={items={[1]={name="minecraft:coal_block",count=64}}}
    docks[DOCK]={online=true,storage=inventories[BARREL]}
    for x=0,w-1 do for z=-(w-1),0 do for y=bottom,-1 do world[key(x,y,z)]="minecraft:stone" end end end
end
local function place(id,h,fuel)
    assert(not at(BAY),"bay occupied")
    robots[id]={x=0,y=0,z=0,h=h,fuel=fuel,digs=0,moves=0,turns=0,items={},slot=1}
    files[id],dirs[id],inbox[id]={},{},{}
end
local function noConfigFiles()
    for id,f in pairs(files) do
        for p in pairs(f) do assert(not p:find("%.json$"),"config file "..p.." on "..id) end
    end
end
local function staged()
    local n=0
    for _ in pairs(queue().staging) do n=n+1 end
    return n
end
local function bayFree()
    if at(BAY) then return false end
    for _,g in pairs(queue().active) do for _,p in ipairs(g.route) do if p==BAY then return false end end end
    return true
end
local function parkedAt(id,p)
    local snap=snapshot(id)
    return snap and not dirs[id]["/.chunk_dig_swarm_setup"] and not snap.grant
        and key(robots[id].x,robots[id].y,robots[id].z)==p and snap.stage==p
end
-- Parked at whichever parking cell the coordinator gave it.
local function parkedOwn(id)
    local s=queue()
    return s and s.parked[id] and parkedAt(id,s.parked[id])
end
local function joinWhenFree(id,h)
    drive(function() return bayFree() and staged()>=id end,60000)
    place(id,h,0)
    launch(id,worker)
end

function auto_define_join_and_finish_layer()
    autoFixture(-1,2)
    place(1,0,0)
    launch(1,worker,"new","2","-1")
    drive(function() return snapshot(1) and staged()>=3 end,60000)
    local q=queue()
    assert(q.auto.definer==1 and q.auto.heading==0 and q.station.facing=="south")
    assert(q.box.x0==0 and q.box.x1==31 and q.box.z0==-31 and q.box.z1==0 and q.box.y0==-1 and q.box.n==2)
    assert(q.parked[1]=="0,-1,-1" and inventories[BARREL].taken>=1)
    assert(not dirs[1]["/.chunk_dig_swarm_setup"])
    assert(files[1]["/startup.lua"]:find('shell.execute("/chunk_dig_swarm","auto")',1,true))
    -- Probe moved straight down and forward without turning.
    local first={}
    for _,e in ipairs(events) do if e.id==1 and e.op=="move" then first[#first+1]=e.p end end
    assert(first[1]=="0,-1,0" and first[2]=="0,-1,-1")
    -- Turtle 2 is placed facing east, with no fuel; it finds the barrel itself.
    joinWhenFree(2,1)
    drive(function() return parkedOwn(2) end,60000)
    assert(robots[2].h==0 and queue().parked[2]~="0,-1,-1")
    -- Turtle 3 faces west.
    joinWhenFree(3,3)
    drive(function() return parkedOwn(3) end,60000)
    -- Every mining assignment covers one chunk, and no two run in the same chunk.
    local maxActive=0
    drive(function()
        local s=queue()
        local seen,n={},0
        for _,g in pairs(s.active) do
            if g.chunk then
                assert(not seen[g.chunk.k],"two assignments in chunk "..g.chunk.k)
                seen[g.chunk.k]=true; n=n+1
            end
        end
        maxActive=math.max(maxActive,n)
        return layerDone(s,-1) and next(s.active)==nil
    end,800000)
    assert(maxActive>=2,"turtles never worked in parallel")
    for x=0,31 do for z=-31,0 do assert(not world[key(x,-1,z)],"left stone at "..key(x,-1,z)) end end
    local dug={}
    for _,e in ipairs(events) do
        if e.op=="dig" then assert(not dug[e.p],"dug twice "..e.p); dug[e.p]=true end
    end
    for id=1,3 do assert(robots[id].y==-1 and robots[id].z==-1,"turtle "..id.." not parked") end
    noConfigFiles()
end

function auto_define_survives_reboot_and_lost_reply()
    autoFixture(-2)
    place(1,0,500)
    files[1]["/startup.lua"]='shell.execute("/chunk_dig", "auto")\n'
    cuts[1]="0,-1,0"
    launch(1,worker,"new","1","-2")
    drive(function() return jobs[1].cut end)
    assert(dirs[1]["/.chunk_dig_swarm_setup"] and not dirs[1]["/.chunk_dig_swarm"] and not queue())
    -- Power returns: coordinator restarts first, the define reply is lost once.
    launch(COORD,coordinator)
    loseKind="define"
    inbox[1]={}
    launch(1,worker,"auto")
    drive(function() return snapshot(1) and not dirs[1]["/.chunk_dig_swarm_setup"] end)
    assert(loseKind==nil and queue().auto.definer==1 and queue().parked[1]=="0,-1,-1")
    assert(robots[1].moves==2 and robots[1].turns==0)
    -- Existing startup logic is kept, and the hook is appended once.
    local start=files[1]["/startup.lua"]
    assert(start:sub(1,36)=='shell.execute("/chunk_dig", "auto")\n',start)
    assert(files[1]["/startup.lua.before_swarm"]=='shell.execute("/chunk_dig", "auto")\n')
    -- Running "new" again cannot start a second quarry or redefine home.
    jobs[1]=nil
    launch(1,worker,"new","1","-2")
    local ok,why=pcall(drive,function() return jobs[1]==nil end)
    assert(not ok and tostring(why):find("Saved swarm state exists",1,true),tostring(why))
    noConfigFiles()
end

function auto_join_recovers_mid_route()
    autoFixture(-1,2)
    place(1,0,0)
    launch(1,worker,"new","2","-1")
    drive(function() return snapshot(1) and staged()>=2 end,60000)
    drive(function() return bayFree() end,60000)
    place(2,2,0)
    cuts[2]="1,-1,0" -- second lane cell, after servicing in the bay
    launch(2,worker)
    drive(function() return jobs[2].cut end,60000)
    local snap=snapshot(2)
    local park=snap.stage
    assert(snap.grant.relocate and snap.stationComplete and park~="0,-1,-1" and queue().parked[2]==park)
    local taken=inventories[BARREL].taken
    jobs[COORD],inbox[COORD]=nil,{}
    inbox[2]={}
    launch(2,worker,"auto")
    local start=clock
    drive(function() return clock>start+10 end)
    -- Without the coordinator it cannot verify the grant, so it holds still.
    assert(robots[2].x==1 and robots[2].z==0 and queue().active[2])
    launch(COORD,coordinator)
    drive(function() return parkedAt(2,park) end,60000)
    assert(inventories[BARREL].taken>=taken and robots[2].h==0 and robots[2].fuel>=900)
end

function coordinator_startup_hook_preserves_existing_startup()
    multishell={}
    files[COORD],dirs[COORD],inbox[COORD]={["/startup.lua"]='shell.run("turtle_wireless_dash")\n'},{},{}
    launch(COORD,coordinator)
    drive(function() return #hosts>0 end)
    multishell=nil
    local start=files[COORD]["/startup.lua"]
    assert(start=='if multishell then shell.openTab("/swarm_coordinator") end\nshell.run("turtle_wireless_dash")\n',start)
    assert(files[COORD]["/startup.lua.before_swarm"]=='shell.run("turtle_wireless_dash")\n')
    launch(COORD,coordinator)
    multishell={}
    drive(function() return #hosts>1 end)
    multishell=nil
    assert(files[COORD]["/startup.lua"]==start,"hook added twice")
end

function auto_join_before_define_is_refused()
    autoFixture(-1)
    place(5,1,0)
    launch(5,worker)
    local ok,why=pcall(drive,function() return jobs[5]==nil end)
    assert(not ok and tostring(why):find("No quarry defined yet",1,true),tostring(why))
    assert(not dirs[5]["/.chunk_dig_swarm_setup"] and not dirs[5]["/.chunk_dig_swarm"] and robots[5].moves==0)
end

local function pickUp(id)
    robots[id],jobs[id],inbox[id]=nil,nil,{}
end

-- Start a turtle sitting in the bay. If a working turtle reserved the bay
-- for a service trip first, the newcomer is refused and lifted out, as a
-- player would, then placed back once the bay is free.
local function joinRetry(id,h,mode)
    for _=1,5 do
        launch(id,worker,mode)
        drive(function() return parkedOwn(id) or jobs[id]==nil end,60000)
        if parkedOwn(id) then return end
        local d,f=dirs[id],files[id]
        pickUp(id)
        drive(function()
            local s=queue()
            local taken={}
            for _,p in pairs(s.parked) do taken[p]=true end
            local open=false
            for _,p in ipairs(s.auto.park) do if s.staging[p] and not taken[p] then open=true end end
            return open and bayFree()
        end,400000)
        place(id,h,0)
        dirs[id],files[id]=d,f
        mode=nil
    end
    error("join never succeeded")
end

function auto_newcomer_picked_up_before_leaving_bay()
    autoFixture(-2,2)
    place(1,0,0)
    launch(1,worker,"new","2","-2")
    drive(function() return snapshot(1) and staged()>=2 end,60000)
    drive(function() return bayFree() end,60000)
    place(2,2,0)
    launch(2,worker)
    drive(function() local s=snapshot(2); return s and s.grant end,60000)
    assert(robots[2].x==0 and robots[2].y==0 and robots[2].z==0)
    local revokedId=queue().active[2].id
    pickUp(2) -- lifted out of the bay before it departed
    local keep2,keepFiles2=dirs[2],files[2]
    local start=clock
    drive(function() return clock>start+30 end)
    assert(queue().active[2]) -- a missed heartbeat alone does not free the bay
    -- Turtle 3 goes in the bay; that cancels turtle 2's join.
    place(3,1,0)
    launch(3,worker)
    drive(function() return parkedOwn(3) end,60000)
    local q=queue()
    assert(q.revoked[2]==revokedId and not q.active[2] and not q.parked[2])
    -- Turtle 1 can use the bay again, and the layer gets finished.
    drive(function() return layerDone(queue(),-1) end,800000)
    -- Turtle 2 put back later forgets its cancelled join and does not move.
    drive(function() return bayFree() end,60000)
    place(2,2,0)
    dirs[2],files[2]=keep2,keepFiles2
    launch(2,worker,"auto")
    local ok,why=pcall(drive,function() return jobs[2]==nil end,60000)
    assert(not ok and tostring(why):find("join was cancelled",1,true),tostring(why))
    assert(not dirs[2]["/.chunk_dig_swarm"] and robots[2].moves==0)
    -- Running it again joins normally.
    inbox[2]={}
    joinRetry(2,2)
end

function auto_newcomer_put_back_resumes()
    autoFixture(-1,2)
    place(1,0,0)
    launch(1,worker,"new","2","-1")
    drive(function() return snapshot(1) and staged()>=2 end,60000)
    drive(function() return bayFree() end,60000)
    place(2,2,0)
    launch(2,worker)
    drive(function() return queue().active[2] end,60000)
    local r=robots[2]
    local keep=dirs[2]
    pickUp(2)
    local start=clock
    drive(function() return clock>start+30 end)
    robots[2]=r
    launch(2,worker)
    drive(function() return parkedOwn(2) end,60000)
    local park=queue().parked[2]
    assert(not queue().revoked or not queue().revoked[2])
    printed={}
    launch(2,worker,"status")
    drive(function() return jobs[2]==nil end)
    assert(printed[1]:find("assignment none | saved "..park.." heading 0 (north)",1,true),printed[1])
    printed={}
    robots[9]={x=5,y=5,z=5,h=0,fuel=0,digs=0,moves=0,turns=0,items={},slot=1}
    files[9],dirs[9],inbox[9]={},{},{}
    launch(9,worker,"status")
    drive(function() return jobs[9]==nil end)
    assert(printed[1]=="No swarm job on this turtle",tostring(printed[1]))
end

function auto_newcomer_picked_up_during_setup_rejoins()
    autoFixture(-2,2)
    place(1,0,0)
    launch(1,worker,"new","2","-2")
    drive(function() return snapshot(1) and staged()>=2 end,60000)
    drive(function() return bayFree() end,60000)
    place(2,2,0)
    launch(2,worker)
    -- The coordinator committed the join, but the reply has not been saved.
    drive(function() return queue().active[2] end,60000)
    assert(dirs[2]["/.chunk_dig_swarm_setup"] and not snapshot(2))
    local keepDirs,keepFiles=dirs[2],files[2]
    pickUp(2)
    place(3,1,0)
    launch(3,worker)
    drive(function() return parkedOwn(3) end,60000)
    assert(queue().revoked[2])
    drive(function() return bayFree() end,60000)
    place(2,2,0)
    dirs[2],files[2]=keepDirs,keepFiles
    joinRetry(2,2,"auto") -- the unfinished setup asks again and gets a new spot
    assert(not queue().revoked[2] and queue().parked[2]~=queue().parked[3])
end

function auto_define_refused_when_coordinator_disk_is_too_small()
    autoFixture(-1)
    FREE=100000
    place(1,0,0)
    launch(1,worker,"new","9","-64")
    local ok,why=pcall(drive,function() return jobs[1]==nil end,60000)
    assert(not ok and tostring(why):find("Coordinator disk too small",1,true),tostring(why))
    assert(not dirs[1]["/.chunk_dig_swarm_setup"] and not dirs[1]["/.chunk_dig_swarm"] and not queue())
    FREE=1000000
end

function auto_low_coordinator_disk_pauses_claims()
    autoFixture(-1)
    place(1,0,0)
    launch(1,worker,"new","1","-1")
    drive(function() return snapshot(1) and queue().replay[1].kind=="claim" end,60000)
    FREE=10000
    drive(function()
        local r=queue().replay[1]
        return r.kind=="claim" and r.reason=="coordinator_disk"
    end,200000)
    local before=0
    for _,e in ipairs(events) do if e.op=="dig" then before=before+1 end end
    local start=clock
    drive(function() return clock>start+60 end)
    local after=0
    for _,e in ipairs(events) do if e.op=="dig" then after=after+1 end end
    assert(after==before and not queue().active[1],"worked while the coordinator disk was low")
    FREE=1000000
    drive(function() return layerDone(queue(),-1) and next(queue().active)==nil end,400000)
end
-- Find-floor ----------------------------------------------------------------
local PENDING="/.chunk_dig_swarm_coordinator_find_floor"
local function ffFixture(bottom,chunks)
    local before=prompts
    READ_ANSWER="yes"
    autoFixture(bottom,chunks,"--find-floor")
    READ_ANSWER=nil
    assert(files[COORD][PENDING] and prompts==before+1,"find-floor was not confirmed once")
end
local function carveLayer(y,w) for x=0,(w or 16)-1 do for z=-((w or 16)-1),0 do world[key(x,y,z)]=nil end end end
local function carveColumn(x,z,top,bottom) for y=top,bottom,-1 do world[key(x,y,z)]=nil end end
local function allDone(s)
    if not s then return false end
    for y=s.box.y0,s.box.y1 do if not layerDone(s,y) then return false end end
    return next(s.active)==nil
end
local function sawDetail(id,text)
    for _,p in ipairs(packets) do
        if p.id==id and tostring(p.msg.detail):find(text,1,true) then return true end
    end
end
local function digsBelow(y)
    local n=0
    for _,e in ipairs(events) do
        if e.op=="dig" then local _,ey=e.p:match("^(-?%d+),(-?%d+)"); if tonumber(ey)<y then n=n+1 end end
    end
    return n
end
local function searches(id)
    local list={}
    for _,g in ipairs(sentGrants) do if g.search and (not id or g.to==id) then list[#list+1]=g end end
    return list
end
-- Column under the first parking cell, where a 1-chunk search starts.
local COLUMN_X,COLUMN_Z=0,-1
local function skippedEntry()
    local i=(COLUMN_X%16)*16+(COLUMN_Z+15)%16+1
    return ("b"):rep(i-1).."c"..("b"):rep(256-i)
end
local function mainGrants(id)
    local list={}
    for _,g in ipairs(sentGrants) do
        if g.to==id and not g.station and not g.relocate then list[#list+1]=g end
    end
    return list
end

function ff_air_descent_then_full_chunk_layers()
    ffFixture(-8)
    for y=-2,-5,-1 do carveLayer(y) end
    world["10,-3,-10"]="minecraft:stone" -- off the column: skipped, by design
    place(1,0,0)
    launch(1,worker,"new","1","-8")
    -- Restart the coordinator during the search: the saved setting is used, no prompt.
    drive(function() local s=queue(); return s and s.active[1] and s.active[1].search end,400000)
    launch(COORD,coordinator)
    drive(function() local s=queue(); return allDone(s) and snapshot(1) and not snapshot(1).grant end,800000)
    assert(prompts==1 and not files[COORD][PENDING])
    local q=queue()
    local f=q.auto.floors[1]
    assert(q.auto.findFloor.maxDepth==384 and f.status=="found" and f.y==-6 and f.at=="0,-1,-1",
        tostring(f.status).." "..tostring(f.y).." "..tostring(f.at))
    for y=-2,-5,-1 do assert(q.layers[y][1]==skippedEntry(),"layer "..y.." not recorded as skipped") end
    for _,y in ipairs({-1,-6,-7,-8}) do assert(q.layers[y][1]=="c","layer "..y.." not mined") end
    for x=0,15 do for z=-15,0 do for _,y in ipairs({-1,-6,-7,-8}) do
        assert(not world[key(x,y,z)],"left stone at "..key(x,y,z))
    end end end
    assert(world["10,-3,-10"]=="minecraft:stone")
    local dug={}
    for _,e in ipairs(events) do
        if e.op=="dig" then
            local _,ey=e.p:match("^(-?%d+),(-?%d+)")
            assert(tonumber(ey)>-2 or tonumber(ey)<-5,"dug inside the skipped band at "..e.p)
            assert(not dug[e.p],"dug twice "..e.p); dug[e.p]=true
        end
    end
    -- Every work assignment carried the setting; one search, then normal layers from the floor.
    local list=searches(1)
    assert(#list==1 and list[1].cells[1]=="0,-2,-1" and list[1].search.bottom==-8)
    local afterSearch=false
    for _,g in ipairs(mainGrants(1)) do
        assert(g.findFloor and g.findFloor.maxDepth==384,"assignment without the quarry setting")
        if g.search then afterSearch=true
        elseif afterSearch then assert(g.chunk.y<=-6 and g.chunk.y>=-8,"assignment above the floor") end
    end
    assert(robots[1].x==0 and robots[1].y==-1 and robots[1].z==-1 and not snapshot(1).floor)
    printed={}
    launch(COORD,coordinator,"status")
    drive(function() return jobs[COORD]==nil end)
    local text=table.concat(printed,"\n")
    assert(text:find("Find-floor: on, up to 384 blocks below the bay",1,true)
        and text:find("chunk 1: mining started at y=-6 (column x=0 z=-1; y=-5..-2 skipped outside it)",1,true),text)
    noConfigFiles()
end

function ff_floor_immediately_below()
    ffFixture(-3)
    place(1,0,0)
    launch(1,worker,"new","1","-3")
    drive(function() return allDone(queue()) end,800000)
    local q=queue()
    assert(q.auto.floors[1].status=="found" and q.auto.floors[1].y==-2)
    for y=-3,-1 do assert(q.layers[y][1]=="c") end
    local list=searches(1)
    assert(#list==1 and digsBelow(-1)==512)
    for x=0,15 do for z=-15,0 do for y=-3,-1 do assert(not world[key(x,y,z)]) end end end
end

function ff_depth_limit_stops_the_chunk()
    local original=SOURCES["/swarm_coordinator.lua"]
    SOURCES["/swarm_coordinator.lua"]=original:gsub("local MAX_FIND_DEPTH=384","local MAX_FIND_DEPTH=4")
    ffFixture(-8)
    SOURCES["/swarm_coordinator.lua"]=original -- saved with the quarry, so this changes nothing
    carveColumn(COLUMN_X,COLUMN_Z,-2,-8)
    place(1,0,0)
    launch(1,worker,"new","1","-8")
    drive(function() local s=queue(); return s and s.auto.floors[1] end,400000)
    launch(COORD,coordinator)
    drive(function()
        local s=queue(); local r=s.replay[1]
        return s.auto.floors[1].status=="limit" and not s.active[1] and r.kind=="claim" and r.reason=="no_safe_patch"
    end,400000)
    local q=queue()
    assert(q.auto.findFloor.maxDepth==4 and q.auto.floors[1].y==-4 and searches(1)[1].search.bottom==-4)
    assert(sawDetail(1,"only air down to the search limit at y=-4"))
    -- Nothing below the top layer was mined or marked done.
    assert(digsBelow(-1)==0)
    for y=-5,-8,-1 do assert(q.layers[y][1]=="u") end
    for y=-2,-4,-1 do assert(Queue.workGet(q,key(COLUMN_X,y,COLUMN_Z))=="clear" and Queue.workGet(q,key(5,y,-5))=="unclaimed") end
    printed={}
    launch(COORD,coordinator,"status")
    drive(function() return jobs[COORD]==nil end)
    local text=table.concat(printed,"\n")
    assert(text:find("chunk 1: STOPPED: search limit reached at y=-4",1,true),text)
end

function ff_hazards_pause_without_progress()
    ffFixture(-9)
    carveColumn(COLUMN_X,COLUMN_Z,-2,-8)
    local function cell(y) return key(COLUMN_X,y,COLUMN_Z) end
    world[cell(-3)]="minecraft:water"
    world[cell(-5)]="allthemodium:allthemodium_ore"
    inspectOverride[cell(-6)]={false,"Unexpected"}
    inspectOverride[cell(-7)]="error"
    robots[5]={x=COLUMN_X,y=-8,z=COLUMN_Z,h=0,fuel=0,digs=0,moves=0,turns=0,items={},slot=1}
    place(1,0,0)
    launch(1,worker,"new","1","-9")
    local function holds(y,text)
        drive(function() return sawDetail(1,text) end,400000)
        local start,moves,digs=clock,robots[1].moves,robots[1].digs
        drive(function() return clock>start+30 end)
        assert(robots[1].y==y and robots[1].moves==moves and robots[1].digs==digs,"moved during: "..text)
        local s=queue()
        assert(s.active[1].search and not s.auto.floors[1] and not snapshot(1).floor)
    end
    holds(-2,"liquid below, chunk 1 at y=-3: minecraft:water; not treated as the floor")
    world[cell(-3)]=nil
    holds(-4,"protected block below, chunk 1 at y=-5: allthemodium:allthemodium_ore")
    assert(world[cell(-5)]=="allthemodium:allthemodium_ore")
    world[cell(-5)]=nil
    holds(-5,"uncertain inspection result below, chunk 1 at y=-6: Unexpected")
    inspectOverride[cell(-6)]=nil
    holds(-6,"cannot inspect below, chunk 1 at y=-7")
    inspectOverride[cell(-7)]=nil
    drive(function() return saw(1,"turtle_down") end,400000)
    local start=clock
    drive(function() return clock>start+65 end)
    assert(robots[1].y==-7 and not snapshot(1).motion and not snapshot(1).floor)
    robots[5]=nil
    drive(function() local f=queue().auto.floors[1]; return f and f.status=="found" end,400000)
    assert(queue().auto.floors[1].y==-9 and digsBelow(-1)==0)
end

function ff_segments_service_and_reboots()
    ffFixture(-280)
    carveColumn(COLUMN_X,COLUMN_Z,-2,-279)
    place(1,0,0)
    launch(1,worker,"new","1","-280")
    -- First segment: patchSize (256) cells of confirmed air, then home.
    drive(function() local f=queue() and queue().auto.floors[1]; return f end,800000)
    local f=queue().auto.floors[1]
    assert(f.status=="searching" and f.y==-257 and #searches(1)==1,f.status.." "..f.y.." "..#searches(1))
    -- The second segment continues the same column after a service trip.
    cuts[1]=key(COLUMN_X,-270,COLUMN_Z)
    drive(function() return jobs[1].cut end,800000)
    local list=searches(1)
    assert(#list==2 and list[2].cells[1]==key(COLUMN_X,-258,COLUMN_Z) and list[2].route[#list[2].route]==key(COLUMN_X,-257,COLUMN_Z))
    local serviced=false
    for _,g in ipairs(sentGrants) do
        if g.to==1 and g.station and g.id>list[1].id and g.id<list[2].id then serviced=true end
    end
    assert(serviced,"no service trip between search segments")
    -- Power cut mid-descent; the coordinator restarts too.
    local id=queue().active[1].id
    inbox[1]={}
    launch(COORD,coordinator)
    launch(1,worker,"auto")
    drive(function() local s=snapshot(1); return s.floor end,400000)
    assert(snapshot(1).floor==-280 and queue().active[1].id==id and #searches(1)==2)
    -- Power cut after the floor was found: it climbs and reports it, no new search.
    jobs[1],inbox[1]=nil,{}
    launch(1,worker,"auto")
    drive(function() local f=queue().auto.floors[1]; return f.status=="found" end,400000)
    assert(queue().auto.floors[1].y==-280 and #searches(1)==2)
    drive(function() return allDone(queue()) end,2000000)
    for x=0,15 do for z=-15,0 do assert(not world[key(x,-280,z)]) end end
    assert(digsBelow(-1)==256 and #searches(1)==2 and prompts==1)
end

function ff_joiner_inherits_setting()
    ffFixture(-3,2)
    carveLayer(-2,32)
    place(1,0,0)
    launch(1,worker,"new","2","-3")
    drive(function() return snapshot(1) and staged()>=2 end,60000)
    joinWhenFree(2,1)
    drive(function()
        for _,g in ipairs(searches(2)) do
            local f=queue().auto.floors[g.chunk.k]
            if f and f.status=="found" then return true end
        end
    end,1500000)
    local joined=false
    for _,line in ipairs(printed) do if line:find("This quarry uses find-floor",1,true) then joined=true end end
    assert(joined)
    for _,g in ipairs(mainGrants(2)) do
        assert(g.findFloor and g.findFloor.maxDepth==384,"joined turtle got an assignment without the setting")
    end
    local g=searches(2)[1]
    assert(queue().auto.floors[g.chunk.k].y==-3 and prompts==1)
end

function ff_does_not_leak_into_next_job()
    ffFixture(-3)
    carveLayer(-2)
    place(1,0,0)
    launch(1,worker,"new","1","-3")
    drive(function() return allDone(queue()) and not snapshot(1).grant end,800000)
    assert(queue().layers[-2][1]==skippedEntry())
    -- Start over: a new coordinator ledger without the flag, same turtle files.
    jobs[1],jobs[COORD]=nil,nil
    files[COORD],dirs[COORD],inbox[COORD]={},{},{}
    for path in pairs(files[1]) do if path:find("^/%.chunk_dig_swarm/") then files[1][path]=nil end end
    dirs[1]["/.chunk_dig_swarm"]=nil
    inbox[1]={}
    for x=0,15 do for z=-15,0 do world[key(x,-1,z)],world[key(x,-3,z)]="minecraft:stone","minecraft:stone" end end
    local r=robots[1]; r.x,r.y,r.z,r.h=0,0,0,0
    local before=#sentGrants
    printed={}
    launch(COORD,coordinator)
    drive(function() return #hosts>1 end)
    assert(table.concat(printed,"\n"):find("Find-floor for the next quarry: off",1,true))
    launch(1,worker,"new","1","-3")
    drive(function() local s=queue(); return s and allDone(s) and not snapshot(1).grant end,800000)
    local q=queue()
    assert(q.auto.findFloor==nil and q.auto.floors==nil)
    for y=-3,-1 do assert(q.layers[y][1]=="c","layer "..y.." not fully traversed") end
    for i=before+1,#sentGrants do assert(not sentGrants[i].findFloor and not sentGrants[i].search) end
end

function disabled_job_with_older_worker()
    autoFixture(-3)
    carveLayer(-2)
    stripCaps[1]=true
    place(1,0,0)
    launch(1,worker,"new","1","-3")
    drive(function() local s=queue(); return s and allDone(s) and not snapshot(1).grant end,800000)
    local q=queue()
    assert(q.auto.findFloor==nil and q.auto.floors==nil and prompts==0)
    for y=-3,-1 do assert(q.layers[y][1]=="c") end
    local air=0
    for _,e in ipairs(events) do if e.op=="move" and e.p:find("^%-?%d+,%-2,") then air=air+1 end end
    assert(air>=256,"air layer was not walked")
    for _,g in ipairs(sentGrants) do assert(not g.findFloor and not g.search) end
end

function ff_refuses_incompatible_workers()
    ffFixture(-3)
    stripCaps[1]=true
    place(1,0,0)
    launch(1,worker,"new","1","-3")
    local ok,why=pcall(drive,function() return jobs[1]==nil end,60000)
    assert(not ok and tostring(why):find("This quarry uses find-floor; update chunk_dig_swarm",1,true),tostring(why))
    assert(not dirs[1]["/.chunk_dig_swarm_setup"] and not queue() and files[COORD][PENDING])
    -- Updated: it defines the quarry. Then it is downgraded before its first claim.
    stripCaps[1]=nil
    robots[1].x,robots[1].y,robots[1].z,robots[1].h=0,0,0,0
    inbox[1]={}
    launch(1,worker,"new","1","-3")
    drive(function() return snapshot(1) end,60000)
    stripCaps[1]=true
    ok,why=pcall(drive,function() return false end,400000)
    assert(not ok and tostring(why):find("Coordinator rejected claim: This quarry uses find-floor",1,true),tostring(why))
    assert(not queue().active[1] or queue().active[1].station)
    -- An older turtle placed in the bay cannot join.
    jobs[1]=nil
    drive(function() return bayFree() end,60000)
    place(2,1,0)
    stripCaps[2]=true
    launch(2,worker)
    ok,why=pcall(drive,function() return jobs[2]==nil end,60000)
    assert(not ok and tostring(why):find("Coordinator refused join: This quarry uses find-floor",1,true),tostring(why))
    assert(not queue().parked[2])
end

function ff_coordinator_confirmation_and_resume()
    files[COORD],dirs[COORD],inbox[COORD]={},{},{}
    READ_ANSWER="no"
    launch(COORD,coordinator,"--find-floor")
    local ok,why=pcall(drive,function() return jobs[COORD]==nil end)
    assert(not ok and tostring(why):find("--find-floor not confirmed; nothing was saved",1,true),tostring(why))
    assert(not files[COORD][PENDING] and prompts==1)
    local warned=table.concat(printed,"\n")
    assert(warned:find("only each chunk's starting column is checked",1,true),warned)
    for _,args in ipairs({{"--find-floor","--find-floor"},{"init","--find-floor"},{"--find-floor","status"},{"--find-flor"}}) do
        jobs[COORD]=nil
        launch(COORD,coordinator,table.unpack(args))
        ok,why=pcall(drive,function() return jobs[COORD]==nil end)
        assert(not ok,"accepted "..table.concat(args," "))
    end
    jobs[COORD]=nil
    ffFixture(-2) -- answers yes (prompt 2)
    assert(prompts==2)
    -- Reboot before any turtle defined the quarry: still armed, no new prompt.
    printed={}
    local n=#hosts
    launch(COORD,coordinator)
    drive(function() return #hosts>n end)
    assert(prompts==2 and table.concat(printed,"\n"):find("Find-floor for the next quarry: on",1,true))
    printed={}
    launch(COORD,coordinator,"--find-floor") -- already confirmed: no second prompt
    drive(function() return #hosts>n+1 end)
    assert(prompts==2 and table.concat(printed,"\n"):find("already confirmed",1,true))
    place(1,0,0)
    launch(1,worker,"new","1","-2")
    drive(function() return snapshot(1) end,60000)
    assert(queue().auto.findFloor.maxDepth==384 and not files[COORD][PENDING])
    assert(table.concat(printed,"\n"):find("Coordinator find-floor: on",1,true))
    -- The flag cannot change an existing quarry; plain resume keeps it.
    launch(COORD,coordinator,"--find-floor")
    ok,why=pcall(drive,function() return jobs[COORD]==nil end)
    assert(not ok and tostring(why):find("only applies when creating a new quarry",1,true),tostring(why))
    launch(COORD,coordinator)
    drive(function() return allDone(queue()) end,800000)
    assert(prompts==2 and queue().auto.floors[1].y==-2)
    printed={}
    launch(1,worker,"status")
    drive(function() return jobs[1]==nil end)
end
'''


class SwarmRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime()
        source = {
            "/" + name: (Path(__file__).parent / name).read_text()
            for name in ("chunk_dig_swarm.lua", "swarm_common.lua",
                         "swarm_coordinator.lua", "swarm_patch_queue.lua")
        }
        self.lua.globals().SOURCES = self.lua.table_from(source)
        self.lua.execute(HARNESS)

    def test_late_joiner_during_worker_power_cut_and_coordinator_restart(self):
        self.lua.globals().late_join_and_reboot()

    def test_worker_waits_two_full_collision_cycles_down(self):
        self.lua.globals().turtle_waits_without_advancing(-1, 0, "down")

    def test_worker_waits_two_full_collision_cycles_up(self):
        self.lua.globals().turtle_waits_without_advancing(1, 0, "up")

    def test_worker_waits_two_full_collision_cycles_in_front(self):
        self.lua.globals().turtle_waits_without_advancing(0, -1, "front")

    def test_reboot_without_coordinator_holds_position(self):
        self.lua.globals().reboot_without_coordinator_holds_position()

    def test_verified_cells_are_transit_only_on_the_next_patch(self):
        self.lua.globals().transit_does_not_redig_verified_cells()

    def test_shared_station_serializes_recovery_and_replayed_packets(self):
        self.lua.globals().station_contention_and_recovery()

    def test_shared_station_holds_on_blocked_route_and_inventory_failures(self):
        self.lua.globals().station_waits_for_supplies_and_clear_route()

    def test_shared_station_requires_round_trip_fuel(self):
        self.lua.globals().station_requires_round_trip_fuel()

    def test_shared_station_makes_room_in_full_barrel_and_full_turtle(self):
        self.lua.globals().station_frees_space_with_selective_fuel()

    def test_shared_station_prefers_carried_coal_blocks_and_unloads_surplus(self):
        self.lua.globals().station_prefers_carried_coal_blocks_and_unloads_surplus()

    def test_shared_station_stops_on_unexpected_fuel_delivery(self):
        self.lua.globals().station_stops_on_unexpected_delivery()

    def test_zero_config_define_join_and_finish_layer(self):
        self.lua.globals().auto_define_join_and_finish_layer()

    def test_zero_config_define_survives_reboot_and_lost_reply(self):
        self.lua.globals().auto_define_survives_reboot_and_lost_reply()

    def test_zero_config_join_recovers_mid_route(self):
        self.lua.globals().auto_join_recovers_mid_route()

    def test_coordinator_startup_hook_preserves_existing_startup(self):
        self.lua.globals().coordinator_startup_hook_preserves_existing_startup()

    def test_zero_config_join_before_define_is_refused(self):
        self.lua.globals().auto_join_before_define_is_refused()

    def test_zero_config_newcomer_picked_up_before_leaving_bay(self):
        self.lua.globals().auto_newcomer_picked_up_before_leaving_bay()

    def test_zero_config_newcomer_put_back_resumes(self):
        self.lua.globals().auto_newcomer_put_back_resumes()

    def test_zero_config_newcomer_picked_up_during_setup_rejoins(self):
        self.lua.globals().auto_newcomer_picked_up_during_setup_rejoins()

    def test_zero_config_define_refused_when_coordinator_disk_is_too_small(self):
        self.lua.globals().auto_define_refused_when_coordinator_disk_is_too_small()
    def test_zero_config_low_coordinator_disk_pauses_claims(self):
        self.lua.globals().auto_low_coordinator_disk_pauses_claims()

    def test_find_floor_air_descent_then_full_chunk_layers(self):
        self.lua.globals().ff_air_descent_then_full_chunk_layers()

    def test_find_floor_immediately_below_top_layer(self):
        self.lua.globals().ff_floor_immediately_below()

    def test_find_floor_depth_limit_stops_chunk_without_mining(self):
        self.lua.globals().ff_depth_limit_stops_the_chunk()

    def test_find_floor_liquid_protected_uncertain_and_turtle_pause(self):
        self.lua.globals().ff_hazards_pause_without_progress()

    def test_find_floor_segments_service_and_reboots(self):
        self.lua.globals().ff_segments_service_and_reboots()

    def test_find_floor_joined_turtle_inherits_setting(self):
        self.lua.globals().ff_joiner_inherits_setting()

    def test_find_floor_does_not_leak_into_next_job(self):
        self.lua.globals().ff_does_not_leak_into_next_job()

    def test_disabled_job_with_older_worker_is_unchanged(self):
        self.lua.globals().disabled_job_with_older_worker()

    def test_find_floor_refuses_incompatible_workers(self):
        self.lua.globals().ff_refuses_incompatible_workers()

    def test_find_floor_confirmation_and_resume(self):
        self.lua.globals().ff_coordinator_confirmation_and_resume()


if __name__ == "__main__":
    unittest.main(verbosity=2)
