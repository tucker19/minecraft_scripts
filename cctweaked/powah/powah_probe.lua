-- Lists every attached peripheral with its types and methods, and reads the
-- energy getters, so you can see what your modpack actually exposes.
-- Usage: powah_probe            (prints to screen)
--        powah_probe out.txt    (also saves to a file)
local args = {...}
local lines = {}
local function out(s) print(s) lines[#lines + 1] = s end

for _, name in ipairs(peripheral.getNames()) do
    out(name .. "  [" .. table.concat({peripheral.getType(name)}, ", ") .. "]")
    local device = peripheral.wrap(name)
    local methods = peripheral.getMethods(name) or {}
    table.sort(methods)
    out("  methods: " .. table.concat(methods, " "))
    for _, m in ipairs({"getEnergy", "getStoredEnergy", "getMaxEnergy", "getEnergyCapacity", "isRunning", "getFuel", "getCoolantInTank"}) do
        if type(device[m]) == "function" then
            local ok, v = pcall(device[m])
            out("  " .. m .. "() = " .. tostring(v) .. (ok and "" or " (error)"))
        end
    end
end

if args[1] then
    local h = fs.open(args[1], "w")
    h.write(table.concat(lines, "\n"))
    h.close()
    print("Saved to " .. args[1])
end
