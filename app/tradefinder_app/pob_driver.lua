-- PoeGoat <-> Path of Building (PoE2) headless driver.
--
-- Run with LuaJIT from PoB's src/ folder (PoB's own files are loaded relative to it):
--   cd <pob>/src && luajit <this file> [<pob>/runtime/lua]
--
-- Protocol: one JSON request per line on stdin, one reply per line on stdout prefixed with
-- "@@POEGOAT " (PoB's own console output goes to stderr). Requests:
--   {"id": 1, "cmd": "ping"}
--   {"id": 2, "cmd": "calc", "key": "<sha1 of xml>", "xml": "<PathOfBuilding2...>",
--    "items": [{"slot": "Weapon 1 Swap", "text": "<PoB or game item text>"}],
--    "weapon_set": 2, "skill": "Oil Grenade", "extra_stats": ["ManaCost"],
--    "tree": {"add": [26196], "remove": [4031], "attr": {"26196": 1}}}      (optional: a respec, v0.4.6)
--   {"id": 3, "cmd": "tree_info", "key": ..., "xml": ...}                     (points used, class, level)
--   {"id": 4, "cmd": "quit"}
-- The build is loaded once per key and restored after every calc, so repeated calcs are fast.

local REPLY = "@@POEGOAT "
local stdout = io.stdout
local stderr = io.stderr

-- Everything PoB prints goes to stderr so stdout carries only protocol lines.
print = function(...)
	local t = { }
	for i = 1, select("#", ...) do t[#t + 1] = tostring((select(i, ...))) end
	stderr:write(table.concat(t, "\t"), "\n")
end

-- lua-utf8 is a C module PoB uses for number formatting and text editing. Headless calcs only need
-- ASCII behaviour, so fall back to the string library when the module isn't installed.
do
	local ok = pcall(require, "lua-utf8")
	if not ok then
		package.loaded["lua-utf8"] = {
			reverse = string.reverse, gsub = string.gsub, find = string.find, sub = string.sub,
			match = string.match, len = string.len, lower = string.lower, upper = string.upper,
			char = string.char, byte = string.byte, format = string.format, gmatch = string.gmatch,
			next = function(s, i, step)
				i = (i or 0) + (step or 1)
				if i < 1 or i > #s then return nil end
				return i
			end,
		}
	end
end

-- PoB's runtime Lua modules (dkjson, xml, sha1, base64): arg[1] or ../runtime/lua next to src/
do
	local rt = arg and arg[1] or "../runtime/lua"
	package.path = rt .. "/?.lua;" .. rt .. "/?/init.lua;" .. package.path
end

-- HeadlessWrapper waits for Enter after a startup error; never let it block on our stdin.
local realRead = io.read
io.read = function() return nil end
local okInit, initErr = pcall(dofile, "HeadlessWrapper.lua")
io.read = realRead
if ConPrintf then
	ConPrintf = function(fmt, ...) stderr:write(string.format(fmt, ...), "\n") end
end

local okJson, json = pcall(require, "dkjson")
if not okJson then
	stdout:write(REPLY, '{"ok":false,"ready":false,"error":"Path of Building runtime files (dkjson) not found"}\n')
	stdout:flush()
	os.exit(3)
end

local function reply(t)
	stdout:write(REPLY, json.encode(t), "\n")
	stdout:flush()
end

if not okInit or not build or not build.calcsTab or (__mainObject__ and __mainObject__.promptMsg) then
	local msg = (not okInit and tostring(initErr)) or (__mainObject__ and __mainObject__.promptMsg) or "build module missing"
	reply({ ok = false, ready = false, error = "Path of Building failed to start: " .. tostring(msg):gsub("%^%d", "") })
	os.exit(3)
end

local DEFAULT_STATS = {
	"CombinedDPS", "TotalDPS", "TotalDot", "TotalDotDPS", "IgniteDPS", "WithIgniteDPS", "BleedDPS", "PoisonDPS",
	"FullDPS", "AverageHit", "AverageDamage", "Speed", "HitChance", "CritChance", "CritMultiplier", "Cooldown",
	"AreaOfEffectRadiusMetres", "ProjectileCount", "TotalEHP", "PhysicalMaximumHitTaken", "FireMaximumHitTaken",
	"ColdMaximumHitTaken", "LightningMaximumHitTaken", "ChaosMaximumHitTaken", "Life", "LifeUnreserved",
	"EnergyShield", "Mana", "ManaUnreserved", "Spirit", "SpiritUnreserved", "Armour", "Evasion", "EvadeChance",
	"PhysicalDamageReduction", "FireResist", "ColdResist", "LightningResist", "ChaosResist", "FireResistOverCap",
	"ColdResistOverCap", "LightningResistOverCap", "ChaosResistOverCap", "Str", "Dex", "Int", "ReqStr", "ReqDex",
	"ReqInt", "LifeRegenRecovery", "ManaRegenRecovery", "EffectiveMovementSpeedMod", "ManaCost", "ManaPerSecondCost",
}

local loadedKey, loadedXml
-- The loaded build's own passive spec. A respec calc changes the spec and leaves it changed (the next
-- respec starts from origTree again); a calc without a respec restores it first. The same goes for
-- mainOutput: calcs always rebuild it, other commands rebuild it when a calc left it stale.
local origTree, treeDirty, outputStale

local function loadBuild(key, xml)
	if loadedKey == key and build and build.calcsTab then
		return
	end
	loadBuildFromXML(xml, "PoeGoat")
	if not (build and build.calcsTab and build.calcsTab.mainOutput) then
		error("Path of Building could not load this build")
	end
	loadedKey, loadedXml = key, xml
	origTree, treeDirty, outputStale = build.spec:CreateUndoState(), false, false
	-- keep our own copy of the override table: the spec keeps (and edits) the one it was loaded with
	local ov = { }
	for id, v in pairs(origTree.hashOverrides or { }) do ov[id] = v end
	origTree.hashOverrides = ov
end

-- Import a node list into the spec with FRESH override/mastery tables. PoB's RestoreUndoState hands the
-- saved table itself to the spec, and the next import's ResetNodes() then deletes the variant overrides
-- from it (e.g. the Gemling's Implanted Gems choice), so a second restore would silently lose them.
local function importTree(st, list, ws, ov, mastery)
	local cov, cws, cm = { }, { }, { }
	for id, v in pairs(ov or st.hashOverrides or { }) do cov[id] = v end
	for id, v in pairs(ws or st.weaponSets or { }) do cws[id] = v end
	for id, v in pairs(mastery or st.masteryEffects or { }) do cm[id] = v end
	local l = { }
	for i, id in ipairs(list or st.hashList) do l[i] = id end
	build.spec:ImportFromNodeList(nil, st.classId, st.ascendClassId, st.secondaryAscendClassId, l, cws, cov, cm)
end

local function restoreTree()
	if treeDirty and origTree then
		importTree(origTree)
		treeDirty, outputStale = false, true
	end
end

local function freshOutput()
	restoreTree()
	if outputStale then
		build.calcsTab:BuildOutput()
		outputStale = false
	end
end

local function groupName(group)
	if not group then return nil end
	for _, gem in ipairs(group.gemList or { }) do
		local gd = gem.gemData
		if gem.enabled ~= false and gd and not (gd.grantedEffect and gd.grantedEffect.support) then
			return gem.nameSpec or (gd and gd.name)
		end
	end
	if group.displayLabel then return group.displayLabel end
	return group.label
end

local function skillList()
	local out = { }
	for i, group in ipairs(build.skillsTab.socketGroupList) do
		out[#out + 1] = {
			index = i, name = groupName(group), enabled = group.enabled ~= false, slot = group.slot,
			set1 = group.set1 ~= false, set2 = group.set2 ~= false, set3 = group.set3 ~= false,
		}
	end
	return out
end

local function findGroup(name)
	if not name or name == "" then return nil end
	local want = name:lower()
	local partial
	for i, group in ipairs(build.skillsTab.socketGroupList) do
		local n = groupName(group)
		if n and group.enabled ~= false then
			if n:lower() == want then return i end
			if not partial and n:lower():find(want, 1, true) then partial = i end
		end
	end
	return partial
end

local function collect(names)
	local out = { }
	local o = build.calcsTab.mainOutput or { }
	for _, k in ipairs(names) do
		local v = o[k]
		if type(v) == "number" and v == v and v ~= math.huge and v ~= -math.huge then
			out[k] = v
		end
	end
	return out
end

local function mainSkillInfo()
	local env = build.calcsTab.mainEnv
	local idx = build.mainSocketGroup
	local group = build.skillsTab.socketGroupList[idx]
	local info = { group = idx, name = groupName(group), weapon_set = env and env.weaponSet or nil }
	local skill = env and env.player and env.player.mainSkill
	if skill and skill.activeEffect and skill.activeEffect.grantedEffect then
		info.active = skill.activeEffect.grantedEffect.name
		local part = skill.activeEffect.srcInstance and skill.activeEffect.srcInstance.statSetIndex
		local sets = skill.activeEffect.grantedEffect.statSets
		if sets and part and sets[part] then info.part = sets[part].label end
	end
	return info
end

-- Points the spec uses, as PoB's top bar counts them (Build.lua EstimatePlayerProgress)
local function treeCounts()
	local used, asc, secAsc, sockets, ws1, ws2, ws3 = build.spec:CountAllocNodes()
	local o = build.calcsTab.mainOutput or { }
	return { used = used, ascendancy = asc, secondary_ascendancy = secAsc, sockets = sockets,
		weapon_set = { ws1, ws2, ws3 }, extra_points = o.ExtraPoints or 0,
		weapon_set_extra = o.PassivePointsToWeaponSetPoints or 0, level = build.characterLevel,
		quest_points = build.acts and build.acts[#build.acts].questPoints or 24,
		max_weapon_set = build.maxWeaponSets or 24 }
end

-- A respec on the loaded build's passive spec: tree = {add = {ids}, remove = {ids}, attr = {[id] = 1|2|3}}.
-- Added nodes are allocated as normal (not weapon-set) nodes; attribute nodes default to Strength like
-- PoB's own tree tab (attr picks 1 Str, 2 Dex, 3 Int). PoeGoat checks connectivity itself before asking.
local function applyTree(t)
	local spec = build.spec
	local st = origTree
	local remove, unknown = { }, { }
	for _, id in ipairs(t.remove or { }) do remove[tonumber(id)] = true end
	local list, have = { }, { }
	for _, id in ipairs(st.hashList) do
		if not remove[id] then list[#list + 1] = id; have[id] = true end
	end
	local added = { }
	for _, id in ipairs(t.add or { }) do
		id = tonumber(id)
		if not id or not spec.nodes[id] then
			unknown[#unknown + 1] = tostring(id)
		elseif not have[id] then
			list[#list + 1] = id; have[id] = true; added[#added + 1] = id
		end
	end
	local ws = { }
	for id, m in pairs(st.weaponSets or { }) do if not remove[id] then ws[id] = m end end
	local ov = { }
	for id, v in pairs(st.hashOverrides or { }) do if not remove[id] then ov[id] = v end end
	local mastery = { }
	for id, v in pairs(st.masteryEffects or { }) do if not remove[id] then mastery[id] = v end end
	importTree(st, list, ws, ov, mastery)
	local attr = t.attr ~= json.null and t.attr or { }
	local picks = { }
	for _, id in ipairs(added) do
		local node = spec.nodes[id]
		if node and node.isAttribute then
			picks[id] = tonumber(attr[tostring(id)] or attr[id]) or 1
		end
	end
	for id, pick in pairs(attr) do         -- an already allocated node: switch its pick (Int -> Dex)
		id = tonumber(id)
		local node = id and spec.nodes[id]
		if node and node.isAttribute and have[id] and not picks[id] then picks[id] = tonumber(pick) or 1 end
	end
	if next(picks) then
		for id, pick in pairs(picks) do spec:SwitchAttributeNode(id, pick) end
		-- SwitchAttributeNode only records the pick; importing again puts it on the allocated nodes
		for id in pairs(picks) do ov[id] = spec.hashOverrides[id] end
		importTree(st, list, ws, ov, mastery)
	end
	if #unknown > 0 then error("not on the passive tree: node " .. table.concat(unknown, ", ")) end
end

local function calc(req)
	loadBuild(req.key, req.xml)
	local itemsTab = build.itemsTab
	local saved = { mainSocketGroup = build.mainSocketGroup, weaponSet = itemsTab.activeItemSet.weaponSet, slots = { }, items = { } }
	local warnings = { }
	local wantTree = req.tree and req.tree ~= json.null
	local ok, err = pcall(function()
		if wantTree then
			treeDirty = true
			applyTree(req.tree)
		else
			restoreTree()
		end
		for _, it in ipairs(req.items or { }) do
			local slot = itemsTab.slots[it.slot]
			if not slot then
				error("unknown slot " .. tostring(it.slot))
			end
			if saved.slots[it.slot] == nil then saved.slots[it.slot] = slot.selItemId or 0 end
			if it.text == nil or it.text == json.null or it.text == "" then
				slot:SetSelItemId(0)
			else
				local item = new("Item"):Item(it.text)
				if not item.base then
					error("Path of Building couldn't read the item for " .. it.slot .. " (unknown base type?)")
				end
				itemsTab:AddItem(item, true)
				saved.items[#saved.items + 1] = item.id
				slot:SetSelItemId(item.id)
				local nmods = #(item.explicitModLines or { }) + #(item.implicitModLines or { })
				if nmods == 0 then
					warnings[#warnings + 1] = it.slot .. ": Path of Building read no mods on this item"
				end
			end
		end
		if req.weapon_set and req.weapon_set ~= json.null then
			itemsTab.activeItemSet.weaponSet = tonumber(req.weapon_set)
		end
		if req.skill and req.skill ~= json.null and req.skill ~= "" then
			local idx = findGroup(req.skill)
			if not idx then error("no enabled skill named " .. tostring(req.skill) .. " in this build") end
			build.mainSocketGroup = idx
		end
		itemsTab:PopulateSlots()
		build.calcsTab:BuildOutput()
	end)
	local result
	if ok then
		local names = { }
		for _, k in ipairs(DEFAULT_STATS) do names[#names + 1] = k end
		for _, k in ipairs(req.extra_stats or { }) do names[#names + 1] = k end
		result = { ok = true, output = collect(names), main_skill = mainSkillInfo(), warnings = warnings }
		if wantTree then result.tree = treeCounts() end
	else
		result = { ok = false, error = tostring(err) }
	end
	-- restore the loaded build (cheap) so the next calc starts from the player's real character
	local rok = pcall(function()
		for slotName, id in pairs(saved.slots) do itemsTab.slots[slotName]:SetSelItemId(id) end
		for _, id in ipairs(saved.items) do
			itemsTab.items[id] = nil
			for i = #itemsTab.itemOrderList, 1, -1 do
				if itemsTab.itemOrderList[i] == id then table.remove(itemsTab.itemOrderList, i) end
			end
		end
		itemsTab.activeItemSet.weaponSet = saved.weaponSet
		build.mainSocketGroup = saved.mainSocketGroup
		itemsTab:PopulateSlots()
		outputStale = true          -- the next calc rebuilds it anyway; other commands call freshOutput()
	end)
	if not rok then loadedKey = nil end -- force a full reload next time
	return result
end

local handlers = {
	ping = function() return { ok = true, pong = true, version = launch and launch.versionNumber or "?" } end,
	calc = calc,
	tree_info = function(req)
		loadBuild(req.key, req.xml)
		freshOutput()
		local alloc = { }
		for id, node in pairs(build.spec.allocNodes) do
			alloc[#alloc + 1] = { id = id, mode = node.allocMode or 0 }
		end
		return { ok = true, counts = treeCounts(), class = build.spec.curClassName,
			ascendancy = build.spec.curAscendClassName, alloc = alloc }
	end,
	skills = function(req)
		loadBuild(req.key, req.xml)
		freshOutput()
		return { ok = true, skills = skillList(), main_skill = mainSkillInfo() }
	end,
}

-- Headless: never write PoB's Settings.xml anywhere
if __mainObject__ and __mainObject__.main then
	__mainObject__.main.SaveSettings = function() end
end

reply({ ok = true, ready = true, version = launch and launch.versionNumber or "?" })
while true do
	local line = io.read("*l")
	if not line then break end
	if line ~= "" then
		local req, _, perr = json.decode(line, 1, nil)
		if not req then
			reply({ ok = false, error = "bad request: " .. tostring(perr) })
		elseif req.cmd == "quit" then
			reply({ id = req.id, ok = true, bye = true })
			break
		else
			local h = handlers[req.cmd]
			local res
			if not h then
				res = { ok = false, error = "unknown command " .. tostring(req.cmd) }
			else
				local ok, r = pcall(h, req)
				res = ok and r or { ok = false, error = tostring(r) }
			end
			res.id = req.id
			reply(res)
		end
	end
end
