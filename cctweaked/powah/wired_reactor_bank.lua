local args = {...}
local BANK_NAME = args[1] or os.getComputerLabel() or ("Bank " .. os.getComputerID())

-- Optional wireless link: without a wireless/ender modem this still runs
-- the local monitor display, it just doesn't broadcast.
local PROTOCOL = "powah_telemetry_v1"
local wirelessModem = peripheral.find("modem", function(_, m) return m.isWireless() end)
if wirelessModem then
    rednet.open(peripheral.getName(wirelessModem))
end

local REFRESH_SECONDS = 2
local TEXT_SCALE = 0.5
local PAGE_SECONDS = 6

-- Peripheral types this bank monitors. Advanced Peripherals documents the
-- reactor as "uraniniteReactor"; older scripts used "uraninite_reactor".
-- Any "powah:...reactor..." type is also treated as a reactor.
local TYPES = {
    "uraniniteReactor",
    "uraninite_reactor",
    "thermo",
}

local function deviceKind(name)
    if peripheral.hasType(name, "thermo") then
        return "thermo"
    end

    for _, ptype in ipairs(TYPES) do
        if peripheral.hasType(name, ptype) then
            return "reactor"
        end
    end

    for _, ptype in ipairs({peripheral.getType(name)}) do
        ptype = tostring(ptype):lower()
        if ptype:find("^powah:") and ptype:find("reactor") then
            return "reactor"
        end
    end
end

-- Older CC builds lack colors.toBlit; fall back to computing the blit hex digit.
local toBlit = colors.toBlit or function(color)
    return string.format("%x", math.floor(math.log(color) / math.log(2) + 0.5))
end

-- Lua 5.3+ folds atan2 into math.atan(y, x).
local atan2 = math.atan2 or math.atan

-- Set this to the actual capacity method if automatic detection fails.
local CAPACITY_METHOD = nil

-- Optional manual capacities in FE, keyed by peripheral name.
local CAPACITY_OVERRIDES = {
    -- ["uraninite_reactor_0"] = 100000000,
}

local screen = peripheral.find("monitor") or term.current()

if screen.setTextScale then
    screen.setTextScale(TEXT_SCALE)
end

screen.setBackgroundColor(colors.black)
screen.setTextColor(colors.white)
screen.setCursorBlink(false)
screen.clear()

local previousRows = {}
local previousWidth, previousHeight = screen.getSize()
local page, pageStarted = 1, os.epoch("utc")

local function read(device, methods)
    for _, method in ipairs(methods) do
        if type(device[method]) == "function" then
            local ok, value = pcall(device[method])
            if ok and value ~= nil then
                return value
            end
        end
    end
end

local function getCapacity(device, name)
    local override = CAPACITY_OVERRIDES[name]

    if type(override) == "number" and override > 0 then
        return override
    end

    if CAPACITY_METHOD then
        return read(device, {CAPACITY_METHOD})
    end

    -- Candidates, not confirmed method names for your installation.
    return read(device, {
        "getMaxEnergy",
        "getEnergyCapacity",
        "getMaxStoredEnergy",
        "getMaxEnergyStored",
        "getEnergyStorage",
        "getCapacity"
    })
end

local function energy(value)
    if type(value) ~= "number" then return "N/A" end

    if value >= 1e9 then
        return string.format("%.2f GFE", value / 1e9)
    elseif value >= 1e6 then
        return string.format("%.2f MFE", value / 1e6)
    elseif value >= 1e3 then
        return string.format("%.2f kFE", value / 1e3)
    end

    return string.format("%.0f FE", value)
end

local function value(v)
    if type(v) == "number" then
        return string.format("%.1f", v)
    end
    return v == nil and "N/A" or tostring(v)
end

while true do
    local names = {}

    local cycleStart = os.epoch("utc")
    local kinds = {}

    for _, name in ipairs(peripheral.getNames()) do
        local kind = deviceKind(name)
        if kind then
            names[#names + 1] = name
            kinds[name] = kind
        end
    end

    -- Natural order so reactor_2 sorts before reactor_10.
    table.sort(names, function(a, b)
        local pa, na = a:match("^(.-)(%d+)$")
        local pb, nb = b:match("^(.-)(%d+)$")
        if pa and pb and pa == pb then
            return tonumber(na) < tonumber(nb)
        end
        return a < b
    end)

    local reactors = {}
    local totalStored, totalCapacity = 0, 0
    local storedCount, capacityCount = 0, 0

    -- Each peripheral call waits for a server tick, so reading devices one
    -- after another took longer than the dashboard's offline timeout once
    -- many were attached. Read every device at the same time instead.
    local function readDevice(name)
        local device = peripheral.wrap(name)
        local data = {name = name, connected = device ~= nil}
        data.kind = kinds[name]

        if device and data.kind == "thermo" then
            data.stored = read(device, {"getStoredEnergy", "getEnergy"})
            data.capacity = getCapacity(device, name)
            data.coolant = read(device, {"getCoolantInTank"})
        elseif device then
            data.stored = read(device, {"getStoredEnergy", "getEnergy"})
            data.capacity = getCapacity(device, name)
            data.running = read(device, {"isRunning"})
            data.fuel = read(device, {"getFuel"})
            data.carbon = read(device, {"getCarbon"})
            data.redstone = read(device, {"getRedstone"})
            data.temperature = read(device, {"getTemperature"})
        end

        return data
    end

    -- Each in-flight call queues a task_complete event, and a computer only
    -- holds 256 events, so read in groups instead of all at once.
    local GROUP = 64
    for start = 1, #names, GROUP do
        local tasks = {}
        for i = start, math.min(#names, start + GROUP - 1) do
            local name = names[i]
            tasks[#tasks + 1] = function() reactors[i] = readDevice(name) end
        end
        parallel.waitForAll((table.unpack or unpack)(tasks))
    end

    for _, data in ipairs(reactors) do
        if type(data.stored) == "number" then
            totalStored = totalStored + data.stored
            storedCount = storedCount + 1

            if type(data.capacity) == "number"
                and data.capacity > 0
            then
                totalCapacity = totalCapacity + data.capacity
                capacityCount = capacityCount + 1
            end
        end

    end

    -- Number reactors and thermos separately: Reactor 1.., Thermo 1..
    local kindCount = {}
    for _, data in ipairs(reactors) do
        kindCount[data.kind] = (kindCount[data.kind] or 0) + 1
        data.index = kindCount[data.kind]
    end

    -- Send every device in ONE message per pass. A computer only queues 256
    -- events and each rednet message uses two, so one message per device
    -- (160 thermos = ~320 events) made the dashboard drop readings, which
    -- then showed as OFFLINE. Names are assigned here, on the wired computer.
    if wirelessModem then
        local interval = REFRESH_SECONDS
            + (os.epoch("utc") - cycleStart) / 1000
        local batch = {}

        for _, data in ipairs(reactors) do
            batch[#batch + 1] = {
                name        = BANK_NAME .. (data.kind == "thermo" and " T" or " R") .. data.index,
                kind        = data.kind,
                connected   = data.connected,
                stored      = data.stored,
                capacity    = data.capacity,
                running     = data.running,
                fuel        = data.fuel,
                carbon      = data.carbon,
                redstone    = data.redstone,
                temperature = data.temperature,
                coolant     = data.coolant,
                -- Lets the dashboard size its offline timeout to this bank.
                interval    = interval,
            }
        end

        rednet.broadcast({
            type = "bank_batch",
            bank = BANK_NAME,
            interval = interval,
            devices = batch,
        }, PROTOCOL)
    end

    local fraction

    if #reactors > 0 and capacityCount == #reactors then
        fraction = math.max(
            0, math.min(1, totalStored / totalCapacity)
        )
    end

    -- A monitor that was broken or detached makes getSize() error or return
    -- nothing, which crashed the frame loop below (the old line 183).
    local sizeOk, width, height = pcall(screen.getSize)
    if not sizeOk or type(width) ~= "number" or type(height) ~= "number" then
        screen = peripheral.find("monitor") or term.current()
        if screen.setTextScale then pcall(screen.setTextScale, TEXT_SCALE) end
        width, height = screen.getSize()
        previousWidth = nil
    end

    if width ~= previousWidth or height ~= previousHeight then
        screen.setBackgroundColor(colors.black)
        screen.clear()
        previousRows = {}
        previousWidth, previousHeight = width, height
    end

    local frame = {}
    local black = toBlit(colors.black)
    local white = toBlit(colors.white)

    for y = 1, height do
        frame[y] = {text = {}, fg = {}, bg = {}}

        for x = 1, width do
            frame[y].text[x] = " "
            frame[y].fg[x] = white
            frame[y].bg[x] = black
        end
    end

    local function text(x, y, message, color, limit)
        if y < 1 or y > height then return end

        message = tostring(message)
        local fg = toBlit(color or colors.white)
        local length = math.min(#message, limit or #message)

        for i = 1, length do
            local px = x + i - 1

            if px >= 1 and px <= width then
                frame[y].text[px] = message:sub(i, i)
                frame[y].fg[px] = fg
                frame[y].bg[px] = black
            end
        end
    end

    local function pixel(x, y, color)
        if x < 1 or x > width or y < 1 or y > height then
            return
        end

        frame[y].text[x] = " "
        frame[y].bg[x] = toBlit(color)
    end

    text(1, 1, BANK_NAME, colors.cyan, width)
    text(
        1, 2,
        "Devices: " .. #reactors
            .. "  |  Display: " .. width .. "x" .. height,
        colors.gray,
        width
    )

    -- Shows whether this bank is actually broadcasting.
    if wirelessModem then
        text(
            1, 3,
            "Broadcasting on " .. PROTOCOL,
            colors.lime,
            width
        )
    else
        text(
            1, 3,
            "No wireless modem - local display only",
            colors.orange,
            width
        )
    end

    -- Use proportional panels instead of fixed screen coordinates.
    local sideBySide = width >= 38 and height >= 18
    local leftWidth = sideBySide
        and math.floor(width * 0.55)
        or width
    local dividerX = leftWidth + 1
    local panelX = dividerX + 2
    local panelWidth = width - panelX + 1

    -- Divide available height evenly between reactors.
    local contentTop = 4
    local availableHeight = height - contentTop + 1
    local count = math.max(1, #reactors)

    -- With many devices the even split leaves 1-3 rows each, which hid
    -- every reading. Switch to one line per device, in columns and pages.
    local compact = #reactors > 0
        and math.floor(availableHeight / count) < 4

    if compact then
        local columnWidth = 27
        local columns = math.max(1, math.floor((leftWidth + 1) / (columnWidth + 1)))
        columnWidth = math.floor((leftWidth + 1) / columns) - 1
        -- Small screens use the bottom row for the combined total.
        local rowsPerColumn = sideBySide and availableHeight or availableHeight - 1

        local function short(v)
            if type(v) ~= "number" then return "N/A" end
            if v >= 1e9 then return string.format("%.2fG", v / 1e9) end
            if v >= 1e6 then return string.format("%.2fM", v / 1e6) end
            if v >= 1e3 then return string.format("%.1fk", v / 1e3) end
            return string.format("%.0f", v)
        end

        local function num(v)
            return type(v) == "number" and string.format("%.0f", v) or "N/A"
        end

        local function pctOf(data)
            if type(data.stored) == "number"
                and type(data.capacity) == "number"
                and data.capacity > 0
            then
                return string.format(" %.0f%%", data.stored / data.capacity * 100)
            end
            return ""
        end

        -- Reactors get five lines (state, stored, max, fuel/C, RS/T);
        -- thermos stay on one line so 160 of them still page reasonably.
        local function entryLines(data)
            local tag = (data.kind == "thermo" and "T" or "R") .. data.index

            if not data.connected then
                return {{tag .. " not connected", colors.red}}
            elseif data.kind == "thermo" then
                return {{
                    tag .. " " .. short(data.stored) .. "/" .. short(data.capacity)
                        .. pctOf(data) .. " C:" .. num(data.coolant),
                    data.coolant == 0 and colors.orange or colors.cyan
                }}
            end

            local state, color = "N/A", colors.gray
            if type(data.running) == "boolean" then
                state = data.running and "RUNNING" or "IDLE"
                color = data.running and colors.lime or colors.orange
            end

            local maxLine = {"Max: N/A", colors.gray}
            if type(data.stored) == "number"
                and type(data.capacity) == "number"
                and data.capacity > 0
            then
                maxLine = {string.format("Max: %s (%.1f%%)",
                    energy(data.capacity),
                    data.stored / data.capacity * 100), colors.white}
            end

            -- Same five lines the full layout has always shown.
            return {
                {"Reactor " .. data.index .. " - " .. state, color},
                {"Stored: " .. energy(data.stored), colors.white},
                maxLine,
                {"Fuel: " .. value(data.fuel) .. " C:" .. value(data.carbon), colors.white},
                {"RS:" .. value(data.redstone) .. " T:" .. value(data.temperature), colors.white},
            }
        end

        -- List devices needing attention first (unreadable, no coolant),
        -- then reactors, then thermos.
        local problems, reactorList, thermoList = {}, {}, {}
        local thermos, noCoolant = 0, 0
        for _, data in ipairs(reactors) do
            local bad = not data.connected or type(data.stored) ~= "number"
            if data.kind == "thermo" then
                thermos = thermos + 1
                if data.coolant == 0 then
                    noCoolant = noCoolant + 1
                    bad = true
                end
            end
            if bad then
                problems[#problems + 1] = data
            elseif data.kind == "thermo" then
                thermoList[#thermoList + 1] = data
            else
                reactorList[#reactorList + 1] = data
            end
        end

        local order = {}
        for _, list in ipairs({problems, reactorList, thermoList}) do
            for _, data in ipairs(list) do order[#order + 1] = data end
        end

        -- Flow variable-height entries into columns, then pages.
        local pageList, current = {}, {}
        local column, row = 0, 0
        for _, data in ipairs(order) do
            local lines = entryLines(data)
            if row + #lines > rowsPerColumn then
                column, row = column + 1, 0
                if column >= columns then
                    pageList[#pageList + 1] = current
                    current, column = {}, 0
                end
            end
            current[#current + 1] = {lines = lines, column = column, row = row}
            row = row + #lines
        end
        if #current > 0 then pageList[#pageList + 1] = current end

        local pages = math.max(1, #pageList)
        local now = os.epoch("utc")

        if now - pageStarted >= PAGE_SECONDS * 1000 then
            page = page + 1
            pageStarted = now
        end
        if page > pages then page = 1 end

        local summary = "R:" .. (#reactors - thermos) .. " T:" .. thermos
            .. "  Problems:" .. #problems
            .. (noCoolant > 0 and (" (no coolant " .. noCoolant .. ")") or "")
            .. (pages > 1 and ("  Pg " .. page .. "/" .. pages) or "")
        text(1, 2, summary .. string.rep(" ", width),
            #problems > 0 and colors.orange or colors.lime, width)

        for _, entry in ipairs(pageList[page] or {}) do
            local x = 1 + entry.column * (columnWidth + 1)
            for i, line in ipairs(entry.lines) do
                text(x, contentTop + entry.row + i - 1, line[1], line[2], columnWidth)
            end
        end
    end

    for index, data in ipairs(compact and {} or reactors) do
        local top = contentTop
            + math.floor((index - 1) * availableHeight / count)
        local bottom = contentTop
            + math.floor(index * availableHeight / count) - 1
        local rowsAvailable = bottom - top + 1
        local row = top

        local function line(message, color)
            if row <= bottom then
                text(1, row, message, color, leftWidth)
                row = row + 1
            end
        end

        if data.kind == "thermo" then
            line("Thermo " .. data.index, colors.cyan)
        else
            local status = "N/A"
            local statusColor = colors.gray

            if type(data.running) == "boolean" then
                status = data.running and "RUNNING" or "IDLE"
                statusColor = data.running and colors.lime or colors.orange
            end

            line("Reactor " .. data.index .. " - " .. status, statusColor)
        end
        line("Stored: " .. energy(data.stored))

        if type(data.stored) == "number"
            and type(data.capacity) == "number"
            and data.capacity > 0
        then
            line(string.format(
                "Max: %s (%.1f%%)",
                energy(data.capacity),
                data.stored / data.capacity * 100
            ))
        else
            line("Max: N/A", colors.gray)
        end

        if data.kind == "thermo" then
            line("Coolant: " .. value(data.coolant) .. " mB")
        elseif leftWidth >= 36 and rowsAvailable >= 8 then
            line("Fuel: " .. value(data.fuel))
            line("Carbon: " .. value(data.carbon))
            line("Redstone: " .. value(data.redstone))
            line("Temperature: " .. value(data.temperature))
        else
            line(
                "Fuel:" .. value(data.fuel)
                    .. " C:" .. value(data.carbon)
            )
            line(
                "RS:" .. value(data.redstone)
                    .. " T:" .. value(data.temperature)
            )
        end

        -- Show network names only when there is spare vertical space.
        if row < bottom then
            line(data.name, colors.gray)
        end
    end

    if #reactors == 0 then
        text(1, 4, "No reactors or thermos found.", colors.red, leftWidth)
        text(1, 5, "Check wired connections.", colors.gray, leftWidth)
    end

    if sideBySide then
        for y = 3, height do
            pixel(dividerX, y, colors.gray)
        end

        local function centered(y, message, color)
            message = tostring(message):sub(1, panelWidth)
            local x = panelX
                + math.floor((panelWidth - #message) / 2)
            text(x, y, message, color, panelWidth)
        end

        centered(4, "COMBINED BUFFER", colors.cyan)

        -- Reserve the lower part of the panel for totals and warnings.
        local graphTop = 6
        local graphBottom = height - 8
        local graphHeight = graphBottom - graphTop + 1

        -- Character cells are taller than they are wide.
        local radiusY = math.max(
            2,
            math.min(
                math.floor((graphHeight - 1) / 2),
                math.floor((panelWidth - 2) / 3.2)
            )
        )
        local radiusX = math.max(
            3,
            math.min(
                math.floor((panelWidth - 2) / 2),
                math.floor(radiusY * 1.6)
            )
        )

        local centerX = panelX + math.floor((panelWidth - 1) / 2)
        local centerY = graphTop + math.floor((graphHeight - 1) / 2)
        local ringColor = colors.lime

        if fraction and fraction < 0.2 then
            ringColor = colors.red
        elseif fraction and fraction < 0.5 then
            ringColor = colors.orange
        end

        for y = centerY - radiusY, centerY + radiusY do
            for x = centerX - radiusX, centerX + radiusX do
                local dx = (x - centerX) / radiusX
                local dy = (y - centerY) / radiusY
                local distance = math.sqrt(dx * dx + dy * dy)

                if distance >= 0.64 and distance <= 1 then
                    local angle = atan2(dx, -dy)

                    if angle < 0 then
                        angle = angle + 2 * math.pi
                    end

                    local color = colors.gray

                    if fraction and fraction > 0
                        and angle / (2 * math.pi) <= fraction
                    then
                        color = ringColor
                    end

                    pixel(x, y, color)
                end
            end
        end

        local percentage = fraction
            and string.format("%.0f%%", fraction * 100)
            or "N/A"

        text(
            centerX - math.floor(#percentage / 2),
            centerY,
            percentage,
            fraction and ringColor or colors.orange
        )

        centered(height - 6, "Total stored", colors.gray)
        centered(
            height - 5,
            storedCount > 0 and energy(totalStored) or "N/A"
        )
        centered(height - 3, "Total capacity", colors.gray)
        centered(
            height - 2,
            fraction and energy(totalCapacity) or "N/A"
        )

        if storedCount < #reactors then
            centered(height, "Missing readings", colors.red)
        elseif #reactors > 0 and not fraction then
            centered(height, "Set capacity API", colors.orange)
        end
    else
        -- Fallback for small terminals, not the intended monitor layout.
        text(
            1, height,
            "Combined stored: "
                .. (storedCount > 0 and energy(totalStored) or "N/A"),
            colors.cyan,
            width
        )
    end

    -- Only transmit rows that changed.
    for y = 1, height do
        local rowText = table.concat(frame[y].text)
        local fg = table.concat(frame[y].fg)
        local bg = table.concat(frame[y].bg)
        local previous = previousRows[y]

        if not previous
            or previous.text ~= rowText
            or previous.fg ~= fg
            or previous.bg ~= bg
        then
            screen.setCursorPos(1, y)
            screen.blit(rowText, fg, bg)
            previousRows[y] = {text = rowText, fg = fg, bg = bg}
        end
    end

    sleep(REFRESH_SECONDS)
end
