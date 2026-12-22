-- Regenerates scorer/tree_nodes.json (passive tree node names, kinds and stats) from Path of Building's
-- tree data. PoeGoat's character sheet uses it to name keystones, notables, ascendancy nodes and jewel
-- sockets in a PoB export, and to total the stats of weapon-set passives.
--
--   luajit scripts/gen_tree_nodes.lua <PathOfBuilding-PoE2>/src/TreeData/1_0/tree.lua <pob version> > scorer/tree_nodes.json
--
-- v0.4.6: also writes "graph": the tree's connections (undirected adjacency, as PoB links them), class and
-- ascendancy start nodes, and per-node flags PoeGoat's path finding needs (respec simulator, tree diff).
--
-- Node kinds: K keystone, N notable, A ascendancy notable, a ascendancy small, S jewel socket,
-- T attribute (+5 to any attribute), C class/ascendancy start, s small passive.
local path, version = arg[1], arg[2] or "?"
local tree = dofile(path)

local function q(s)
	return '"' .. tostring(s):gsub('[%c"\\]', function(c)
		if c == '"' then return '\\"' elseif c == "\\" then return "\\\\" elseif c == "\n" then return "\\n" end
		return string.format("\\u%04x", c:byte())
	end) .. '"'
end

local ids = { }
for id in pairs(tree.nodes) do ids[#ids + 1] = id end
table.sort(ids)
local out = { }
for _, id in ipairs(ids) do
	local n = tree.nodes[id]
	if type(n) == "table" and n.name and not n.isOnlyImage then
		local kind
		if n.classesStart or n.classStartIndex or n.isAscendancyStart then kind = "C"
		elseif n.isKeystone then kind = "K"
		elseif n.isJewelSocket then kind = "S"
		elseif n.ascendancyName then kind = n.isNotable and "A" or "a"
		elseif n.isNotable then kind = "N"
		elseif n.isAttribute then kind = "T"
		else kind = "s" end
		local stats = { }
		for _, s in ipairs(n.stats or { }) do stats[#stats + 1] = q(s) end
		out[#out + 1] = string.format('%s:[%s,%s,%s,[%s]]', q(id), q(n.name), q(kind), q(n.ascendancyName or ""),
			table.concat(stats, ","))
	end
end
-- graph: undirected adjacency between nodes PoeGoat knows (PassiveTree.lua links both ends of every
-- connection, skipping image-only nodes and self links)
local known = { }
for _, id in ipairs(ids) do
	local n = tree.nodes[id]
	if type(n) == "table" and n.name and not n.isOnlyImage then known[id] = true end
end
local adj = { }
local function link(a, b)
	adj[a] = adj[a] or { }
	adj[a][b] = true
end
for _, id in ipairs(ids) do
	local n = tree.nodes[id]
	if known[id] then
		for _, c in ipairs(n.connections or { }) do
			if known[c.id] and c.id ~= id then link(id, c.id); link(c.id, id) end
		end
	end
end
local adjOut, flagOut, unlockOut, classOut, ascOut, groupOut = { }, { }, { }, { }, { }, { }
for _, id in ipairs(ids) do
	if adj[id] then
		local l = { }
		for o in pairs(adj[id]) do l[#l + 1] = o end
		table.sort(l)
		for i = 1, #l do l[i] = tostring(l[i]) end
		adjOut[#adjOut + 1] = string.format('%s:[%s]', q(id), table.concat(l, ","))
	end
	local n = tree.nodes[id]
	if known[id] then
		local f = ""
		if n.isFreeAllocate then f = f .. "f" end
		if n.isOnlyWeaponSet then f = f .. "w" end
		if n.isMultipleChoice then f = f .. "M" end
		if n.isMultipleChoiceOption then f = f .. "m" end
		if n.isAttribute then f = f .. "t" end
		if n.containJewelSocket then f = f .. "j" end
		if n.group then groupOut[#groupOut + 1] = string.format('%s:%d', q(id), n.group) end
		if f ~= "" then flagOut[#flagOut + 1] = string.format('%s:%s', q(id), q(f)) end
		if n.unlockConstraint and n.unlockConstraint.nodes then
			local l = { }
			for _, u in ipairs(n.unlockConstraint.nodes) do l[#l + 1] = tostring(u) end
			unlockOut[#unlockOut + 1] = string.format('%s:[%s]', q(id), table.concat(l, ","))
		end
		for _, cls in ipairs(n.classesStart or { }) do classOut[#classOut + 1] = string.format('%s:%d', q(cls), id) end
		if n.isAscendancyStart and n.ascendancyName then
			ascOut[#ascOut + 1] = string.format('%s:%d', q(n.ascendancyName), id)
		end
	end
end
table.sort(classOut)
table.sort(ascOut)
io.write('{"_source":', q("Path of Building PoE2 " .. version .. " src/TreeData/1_0/tree.lua (MIT)"),
	',"_format":"id: [name, kind, ascendancy, stats]; kinds K keystone, N notable, A/a ascendancy notable/small, S jewel socket, T attribute, C start, s small. graph.adj: id -> linked ids; graph.flags: f free, w weapon-set only, M/m multiple choice/option, t attribute, j contains jewel socket; graph.unlock: id -> nodes that must be allocated first; graph.group: id -> visual node group (PoB group)",\n"nodes":{\n',
	table.concat(out, ",\n"), "\n},\n\"graph\":{\"class_starts\":{", table.concat(classOut, ","),
	"},\n\"asc_starts\":{", table.concat(ascOut, ","), "},\n\"flags\":{", table.concat(flagOut, ","),
	"},\n\"unlock\":{", table.concat(unlockOut, ","), "},\n\"group\":{", table.concat(groupOut, ","), "},\n\"adj\":{\n", table.concat(adjOut, ",\n"), "\n}}}\n")
