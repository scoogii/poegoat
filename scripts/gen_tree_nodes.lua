-- Regenerates scorer/tree_nodes.json (passive tree node names, kinds and stats) from Path of Building's
-- tree data. PoeGoat's character sheet uses it to name keystones, notables, ascendancy nodes and jewel
-- sockets in a PoB export, and to total the stats of weapon-set passives.
--
--   luajit scripts/gen_tree_nodes.lua <PathOfBuilding-PoE2>/src/TreeData/1_0/tree.lua <pob version> > scorer/tree_nodes.json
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
		if n.classStartIndex or n.isAscendancyStart then kind = "C"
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
io.write('{"_source":', q("Path of Building PoE2 " .. version .. " src/TreeData/1_0/tree.lua (MIT)"),
	',"_format":"id: [name, kind, ascendancy, stats]; kinds K keystone, N notable, A/a ascendancy notable/small, S jewel socket, T attribute, C start, s small",\n"nodes":{\n',
	table.concat(out, ",\n"), "\n}}\n")
