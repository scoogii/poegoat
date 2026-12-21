-- Regenerates scorer/pob_bases.json (item base type, requirements and weapon base stats) from Path of
-- Building's item data. PoeGoat's character sheet shows them next to each equipped item.
--
--   luajit scripts/gen_pob_bases.lua <PathOfBuilding-PoE2>/src/Data/Bases <pob version> > scorer/pob_bases.json
local dir, version = arg[1], arg[2] or "?"
local files = { "amulet", "axe", "belt", "body", "boots", "bow", "claw", "crossbow", "dagger", "flail", "flask",
	"focus", "gloves", "helmet", "jewel", "mace", "quiver", "ring", "sceptre", "shield", "spear", "staff", "sword",
	"talisman", "traptool", "wand" }
local bases = { }
for _, f in ipairs(files) do
	local fn = loadfile(dir .. "/" .. f .. ".lua")
	if fn then fn()(bases) end
end
local function q(s)
	return '"' .. tostring(s):gsub('[%c"\\]', function(c)
		if c == '"' then return '\\"' elseif c == "\\" then return "\\\\" end
		return string.format("\\u%04x", c:byte())
	end) .. '"'
end
local rows, seen = { }, { }
local keys = { }
for k in pairs(bases) do keys[#keys + 1] = k end
table.sort(keys)
for _, k in ipairs(keys) do
	local b = bases[k]
	if b.name and not b.hidden and not seen[b.name] then
		seen[b.name] = true
		local r = b.req or { }
		local w = b.weapon
		local wtxt = "null"
		if w then
			wtxt = string.format("[%s,%s,%s,%s]", w.PhysicalMin or 0, w.PhysicalMax or 0, w.CritChanceBase or 0,
				w.AttackRateBase or 0)
		end
		local tags = { }
		for t in pairs(b.tags or { }) do if t == "cannon" then tags[#tags + 1] = q(t) end end
		rows[#rows + 1] = string.format("%s:[%s,[%d,%d,%d,%d],%s,[%s]]", q(b.name), q(b.type or ""), r.level or 0,
			r.str or 0, r.dex or 0, r.int or 0, wtxt, table.concat(tags, ","))
	end
end
table.sort(rows)
io.write('{"_source":', q("Path of Building PoE2 " .. version .. " src/Data/Bases (MIT; item data (c) Grinding Gear Games)"),
	',"_format":"name: [type, [level, str, dex, int], weapon [phys min, phys max, crit %, attacks/s] or null, tags]",\n"bases":{\n',
	table.concat(rows, ",\n"), "\n}}\n")
