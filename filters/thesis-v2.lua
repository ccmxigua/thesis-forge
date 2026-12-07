local List = require 'pandoc.List'

local function stringify(x)
  if x == nil then
    return ''
  end
  if type(x) == 'boolean' then
    return x and 'true' or 'false'
  end
  return pandoc.utils.stringify(x)
end

local function trim(s)
  s = stringify(s)
  s = s:gsub('^[ \t\r\n\f\v]+', ''):gsub('[ \t\r\n\f\v]+$', '')
  s = s:gsub('[ \t\r\n\f\v]+', ' ')
  return s
end

local function meta_bool(meta, key, default)
  local v = meta[key]
  if v == nil then
    return default
  end
  if type(v) == 'boolean' then
    return v
  end
  if type(v) == 'number' then
    return v ~= 0
  end
  local s = trim(v):lower()
  if s == '' then
    return default
  end
  if s == 'true' or s == '1' or s == 'yes' then
    return true
  end
  if s == 'false' or s == '0' or s == 'no' then
    return false
  end
  error(string.format('metadata.%s must be boolean, true/false, yes/no, or 0/1; got %s', key, s))
end

local function meta_str(meta, key)
  return trim(meta[key])
end

local function meta_rows(meta, key)
  local rows = {}
  local value = meta[key]
  if value == nil then return rows end

  if type(value) ~= 'table' then
    error(string.format('metadata.%s must be a list of {label, value} rows', key))
  end
  local items = value
  if value.t == 'MetaList' then
    items = value.c or {}
  end
  for _, item in ipairs(items) do
    if type(item) == 'table' and item.t == 'MetaMap' then
      item = item.c or {}
    end
    if type(item) == 'table' then
      local labelRaw = item.label or item.name or item.key
      local valueRaw = item.value or item.text or item.content
      if labelRaw == nil then labelRaw = '' end
      if valueRaw == nil then valueRaw = '' end
      local label = trim(labelRaw)
      local row_value = trim(valueRaw)
      if label ~= '' or row_value ~= '' then
        table.insert(rows, { label = label, value = row_value })
      end
    else
      error(string.format('metadata.%s contains a non-mapping item', key))
    end
  end

  return rows
end

local function meta_strings(meta, key)
  local rows = {}
  local value = meta[key]
  if value == nil then return rows end
  if type(value) ~= 'table' then
    error(string.format('metadata.%s must be a list of strings', key))
  end
  local items = value.t == 'MetaList' and (value.c or {}) or value
  for _, item in ipairs(items) do
    if type(item) == 'table' and item.t == 'MetaInlines' then
      item = item.c or {}
    end
    local s = trim(item)
    if s ~= '' then table.insert(rows, s) end
  end
  return rows
end

local function has_meta(meta, key)
  return meta[key] ~= nil
end

local function style_attr(style)
  return pandoc.Attr('', {}, { ['custom-style'] = style })
end

local function styled_para(text_or_inlines, style)
  local para
  if type(text_or_inlines) == 'string' then
    para = pandoc.Para({ pandoc.Str(text_or_inlines) })
  else
    para = pandoc.Para(text_or_inlines)
  end
  return pandoc.Div({ para }, style_attr(style))
end

local function clone_para_with_style(para, style)
  return pandoc.Div({ para }, style_attr(style))
end

local function styled_attr(original, style)
  local id = original and original.identifier or ''
  local classes = {}
  local attributes = {}
  if original then
    for _, class in ipairs(original.classes or {}) do table.insert(classes, class) end
    for key, value in pairs(original.attributes or {}) do attributes[key] = value end
  end
  attributes['custom-style'] = style
  return pandoc.Attr(id, classes, attributes)
end

local function clone_header_with_style(source, style, content)
  local h = pandoc.Header(source.level, content or source.content)
  h.attr = styled_attr(source.attr, style)
  return h
end

local function prefixed_header_content(block, prefix)
  local content = { pandoc.Str(prefix), pandoc.Space() }
  for _, inline in ipairs(block.content) do
    table.insert(content, inline)
  end
  return content
end

local function pagebreak()
  if FORMAT:match('docx') then
    return pandoc.RawBlock('openxml', '<w:p xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:r><w:br w:type="page"/></w:r></w:p>')
  elseif FORMAT:match('latex') then
    return pandoc.RawBlock('tex', '\\newpage')
  else
    return pandoc.HorizontalRule()
  end
end

local function empty_para(style)
  return styled_para('', style or 'Normal')
end

local function starts_with(s, prefix)
  return s:sub(1, #prefix) == prefix
end

local function english_title_from_block(block)
  if block.t == 'Div' and block.classes:includes('english-title') then
    return trim(pandoc.utils.stringify(block))
  end
  if block.t == 'RawBlock' and block.format == 'latex' then
    return trim(block.text:match('\\begin%s*{english%-title}%s*(.-)%s*\\end%s*{english%-title}') or '')
  end
  return ''
end

local function is_cn_abstract(title)
  local t = trim(title)
  return t == '摘要' or t == '摘 要'
end

local function is_en_abstract(title)
  return trim(title):lower() == 'abstract'
end

local function is_ack(title)
  local t = trim(title)
  return t == '后记' or t == '后 记' or t == '致谢' or t == '致 谢'
end

local function is_refs(title)
  return trim(title) == '参考文献'
end

local function is_appendix(title)
  return starts_with(trim(title), '附录')
end

local function is_research_outputs(title)
  local t = trim(title)
  return t == '在学期间发表的学术论文与研究成果'
end

local function make_label_value_blocks(label_style, value_style, label, value)
  local blocks = List:new()
  if trim(label) ~= '' then
    blocks:insert(styled_para(label, label_style))
  end
  if trim(value) ~= '' then
    blocks:insert(styled_para(value, value_style))
  end
  return blocks
end

local function xml_escape(s)
  s = stringify(s or '')
  s = s:gsub('&', '&amp;')
  s = s:gsub('<', '&lt;')
  s = s:gsub('>', '&gt;')
  s = s:gsub('"', '&quot;')
  return s
end

local function with_cn_colon(label)
  label = trim(label)
  if label == '' then
    return ''
  end
  if label:match('[：:]$') then
    return label
  end
  return label .. '：'
end

local function openxml_table_cell(text, width, align, size, bold, east_asia)
  local rpr = string.format(
    '<w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="%s" w:cs="Times New Roman"/>%s<w:sz w:val="%s"/><w:szCs w:val="%s"/></w:rPr>',
    xml_escape(east_asia or 'SimSun'),
    bold and '<w:b/><w:bCs/>' or '',
    tostring(size or 28),
    tostring(size or 28)
  )
  return string.format(
    '<w:tc>' ..
      '<w:tcPr><w:tcW w:w="%s" w:type="dxa"/></w:tcPr>' ..
      '<w:p>' ..
        '<w:pPr><w:jc w:val="%s"/><w:spacing w:line="240" w:lineRule="auto"/></w:pPr>' ..
        '<w:r>%s<w:t xml:space="preserve">%s</w:t></w:r>' ..
      '</w:p>' ..
    '</w:tc>',
    tostring(width),
    align or 'center',
    rpr,
    xml_escape(text ~= '' and text or ' ')
  )
end

local function openxml_table(rows, widths, opts)
  opts = opts or {}
  local parts = {
    '<w:tbl xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">',
    '<w:tblPr>',
    '<w:tblW w:w="0" w:type="auto"/>',
    string.format('<w:jc w:val="%s"/>', opts.align or 'center'),
    '<w:tblBorders>' ..
      '<w:top w:val="nil"/><w:left w:val="nil"/><w:bottom w:val="nil"/><w:right w:val="nil"/>' ..
      '<w:insideH w:val="nil"/><w:insideV w:val="nil"/>' ..
    '</w:tblBorders>',
    string.format('<w:tblLayout w:type="%s"/>', opts.layout or 'autofit'),
    '</w:tblPr>',
    '<w:tblGrid>'
  }
  for _, width in ipairs(widths) do
    table.insert(parts, string.format('<w:gridCol w:w="%s"/>', tostring(width)))
  end
  table.insert(parts, '</w:tblGrid>')
  for _, row in ipairs(rows) do
    table.insert(parts, '<w:tr>')
    for idx, cell in ipairs(row) do
      table.insert(parts, openxml_table_cell(cell.text or '', widths[idx], cell.align, cell.size, cell.bold, cell.eastAsia))
    end
    table.insert(parts, '</w:tr>')
  end
  table.insert(parts, '</w:tbl>')
  return pandoc.RawBlock('openxml', table.concat(parts))
end

local function make_cover_info_table(rows)
  local xml_rows = {}
  for _, row in ipairs(rows) do
    table.insert(xml_rows, {
      { text = with_cn_colon(row.label), align = 'distribute', size = 28, bold = false, eastAsia = 'SimSun' },
      { text = trim(row.value), align = 'center', size = 28, bold = false, eastAsia = 'SimSun' },
    })
  end
  return openxml_table(xml_rows, {2292, 3947}, { align = 'center', layout = 'autofit' })
end

local function pair_title_page_rows(rows)
  local paired = {}
  local i = 1
  while i <= #rows do
    local left = rows[i] or { label = '', value = '' }
    local right = rows[i + 1] or { label = '', value = '' }
    table.insert(paired, {
      { text = with_cn_colon(left.label), align = 'distribute', size = 28, bold = true, eastAsia = 'SimSun' },
      { text = trim(left.value), align = 'center', size = 28, bold = true, eastAsia = 'SimSun' },
      { text = with_cn_colon(right.label), align = 'distribute', size = 28, bold = true, eastAsia = 'SimSun' },
      { text = trim(right.value), align = 'center', size = 28, bold = true, eastAsia = 'SimSun' },
    })
    i = i + 2
  end
  return paired
end

local function make_title_page_table(rows)
  return openxml_table(pair_title_page_rows(rows), {2392, 1946, 1842, 2199}, { align = 'center', layout = 'autofit' })
end

local function append_info_rows(blocks, label_style, value_style, rows)
  for _, row in ipairs(rows) do
    for _, b in ipairs(make_label_value_blocks(label_style, value_style, row.label, row.value)) do
      blocks:insert(b)
    end
  end
end

local function split_cover_degree_line(line)
  line = trim(line)
  if line == '' then
    return '', ''
  end
  if starts_with(line, '天津财经大学') then
    local suffix = trim(line:gsub('^天津财经大学', ''))
    if suffix ~= '' then
      return '天津财经大学', suffix
    end
  end
  return line, ''
end

local function inject_blank_lines(blocks, count, style)
  for _ = 1, count do
    blocks:insert(empty_para(style))
  end
end

local function build_frontmatter(meta, en_title_override, has_explicit_title_page)
  local blocks = List:new()
  local insert_cover = meta_bool(meta, 'insert_cover', true)
  local insert_title_page = meta_bool(meta, 'insert_title_page', true) and not has_explicit_title_page

  if insert_cover then
    local cover_degree_line = meta_str(meta, 'cover_degree_line')
    local cover_top_lines = meta_strings(meta, 'cover_top_lines')
    local top_lines_defined = false
    if has_meta(meta, 'cover_top_lines_defined') then
      top_lines_defined = meta_bool(meta, 'cover_top_lines_defined', false)
    else
      -- Direct/legacy callers without the mapper still get explicit-list
      -- semantics when they provide cover_top_lines themselves.
      top_lines_defined = has_meta(meta, 'cover_top_lines')
    end
    if not top_lines_defined and #cover_top_lines == 0 and cover_degree_line ~= '' then
      -- Legacy metadata had one combined line. Prefer explicit top_lines.
      local legacy_top, legacy_degree = split_cover_degree_line(cover_degree_line)
      if legacy_top ~= '' then table.insert(cover_top_lines, legacy_top) end
      if legacy_degree ~= '' then table.insert(cover_top_lines, legacy_degree) end
    end
    local cn_title = meta_str(meta, 'cn_title')
    local cn_subtitle = meta_str(meta, 'cn_subtitle')
    local subtitle_prefix = meta_str(meta, 'cover_subtitle_prefix')
    if subtitle_prefix == '' then subtitle_prefix = '——' end
    local discipline = meta_str(meta, 'discipline')
    local student_id = meta_str(meta, 'student_id')
    local author = meta_str(meta, 'author')
    local advisor = meta_str(meta, 'advisor')
    local co_advisor = meta_str(meta, 'co_advisor')
    local submit_date_cn = meta_str(meta, 'submit_date_cn')

    if #cover_top_lines > 0 or cn_title ~= '' then
      -- An explicit nonblank cover prefix owns the first rendered page.
      -- Keep Pandoc's title/author metadata for the DOCX core properties;
      -- mark the boundary so the DOCX postprocessor can remove only the
      -- writer-generated body prelude before the authored cover.
      if FORMAT == 'docx' and top_lines_defined then
        for _, top_line in ipairs(cover_top_lines) do
          if trim(top_line) ~= '' then
            blocks:insert(pandoc.Para({pandoc.Str('TJUFE_EXPLICIT_OUTER_COVER_BOUNDARY')}))
            break
          end
        end
      end
      for _, top_line in ipairs(cover_top_lines) do
        blocks:insert(styled_para(top_line, 'Cover Top Line'))
      end
      inject_blank_lines(blocks, 1)
      if cn_title ~= '' then
        blocks:insert(styled_para(cn_title, 'Title'))
      end
      if cn_subtitle ~= '' then
        blocks:insert(styled_para(subtitle_prefix .. cn_subtitle, 'Subtitle'))
      end
      inject_blank_lines(blocks, 2)
      local cover_rows = meta_rows(meta, 'cover_info_rows')
      local cover_rows_defined
      if has_meta(meta, 'cover_info_rows_defined') then
        cover_rows_defined = meta_bool(meta, 'cover_info_rows_defined', false)
      else
        cover_rows_defined = has_meta(meta, 'cover_info_rows')
      end
      if not cover_rows_defined then
        cover_rows = {
          { label = '专业名称', value = discipline },
          { label = '作者学号', value = student_id },
          { label = '论文作者', value = author },
          { label = '指导教师', value = advisor },
          { label = '合作导师', value = co_advisor },
        }
      end
      blocks:insert(make_cover_info_table(cover_rows))
      inject_blank_lines(blocks, 4)
      if submit_date_cn ~= '' then
        blocks:insert(styled_para(submit_date_cn, 'CoverDate'))
      end
      blocks:insert(pagebreak())
    end
  end

  if insert_title_page then
    local class_no = meta_str(meta, 'class_no')
    local udc = meta_str(meta, 'udc')
    local confidentiality = meta_str(meta, 'confidentiality')
    local degree_type = meta_str(meta, 'degree_type')
    local cn_title = meta_str(meta, 'cn_title')
    local cn_subtitle = meta_str(meta, 'cn_subtitle')
    local subtitle_prefix = meta_str(meta, 'cover_subtitle_prefix')
    if subtitle_prefix == '' then subtitle_prefix = '——' end
    local en_title = trim(en_title_override)
    if en_title == '' then en_title = meta_str(meta, 'en_title') end
    local en_subtitle = meta_str(meta, 'en_subtitle')
    local college = meta_str(meta, 'college')
    local discipline = meta_str(meta, 'discipline')
    local author = meta_str(meta, 'author')
    local advisor = meta_str(meta, 'advisor')
    local co_advisor = meta_str(meta, 'co_advisor')
    local research_direction = meta_str(meta, 'research_direction')
    local defense_date = meta_str(meta, 'defense_date')
    local degree_conferral_date = meta_str(meta, 'degree_conferral_date')
    local doctoral_subject = meta_str(meta, 'doctoral_subject')
    local doctoral_direction = meta_str(meta, 'doctoral_research_direction')
    local doctoral_student_name = meta_str(meta, 'doctoral_student_name')
    local doctoral_defense_date = meta_str(meta, 'doctoral_defense_date')
    local doctoral_degree_date = meta_str(meta, 'doctoral_degree_date')
    local title_page_rows = meta_rows(meta, 'title_page_info_rows')

    local title_rows_defined
    if has_meta(meta, 'title_page_info_rows_defined') then
      title_rows_defined = meta_bool(meta, 'title_page_info_rows_defined', false)
    else
      title_rows_defined = has_meta(meta, 'title_page_info_rows')
    end
    if title_rows_defined then
      -- overlay provides custom info_fields; use them as-is
    elseif meta_str(meta, 'degree_level') == 'doctor' then
      title_page_rows = {
        { label = '论文作者', value = author },
        { label = '指导教师', value = advisor },
        { label = '申请学位', value = meta_str(meta, 'doctoral_apply_degree') ~= '' and meta_str(meta, 'doctoral_apply_degree') or '管理学博士' },
        { label = '培养单位', value = meta_str(meta, 'doctoral_college') ~= '' and meta_str(meta, 'doctoral_college') or college },
        { label = '学科专业', value = meta_str(meta, 'doctoral_major') ~= '' and meta_str(meta, 'doctoral_major') or discipline },
        { label = '研究方向', value = doctoral_direction },
        { label = '答辩委员会主席', value = meta_str(meta, 'doctoral_committee_chair') },
        { label = '论文评阅人', value = meta_str(meta, 'doctoral_reviewers') ~= '' and meta_str(meta, 'doctoral_reviewers') or '匿名评审' },
      }
    else
      title_page_rows = {
        { label = '所属学院', value = college },
        { label = '专业名称', value = discipline },
        { label = '一级学科', value = meta_str(meta, 'first_discipline') },
        { label = '二级学科', value = meta_str(meta, 'second_discipline') },
        { label = '研究方向', value = research_direction },
        { label = '论文作者', value = author },
        { label = '指导教师', value = advisor },
        { label = '合作导师', value = co_advisor },
        { label = '答辩日期', value = defense_date },
        { label = '学位授予日期', value = degree_conferral_date },
      }
    end

    if degree_type ~= '' or cn_title ~= '' then
      if class_no ~= '' then
        blocks:insert(styled_para('分类号：' .. class_no, 'Title Page Meta'))
      end
      if udc ~= '' then
        blocks:insert(styled_para('UDC：' .. udc, 'Title Page Meta'))
      end
      if confidentiality ~= '' then
        blocks:insert(styled_para('密  级：' .. confidentiality, 'Title Page Meta'))
      end
      inject_blank_lines(blocks, 1)
      if degree_type ~= '' then
        blocks:insert(styled_para(degree_type, 'Title Page Degree'))
      end
      inject_blank_lines(blocks, 1)
      if cn_title ~= '' then
        blocks:insert(styled_para(cn_title, 'Title'))
      end
      if cn_subtitle ~= '' then
        blocks:insert(styled_para(subtitle_prefix .. cn_subtitle, 'Subtitle'))
      end
      inject_blank_lines(blocks, 3)
      if en_title ~= '' then
        blocks:insert(styled_para(en_title, 'English Title'))
      end
      if en_subtitle ~= '' then
        blocks:insert(styled_para('——' .. en_subtitle, 'English Subtitle'))
      end
      inject_blank_lines(blocks, 5)
      blocks:insert(make_title_page_table(title_page_rows))
      blocks:insert(pagebreak())
    end
  end

  return blocks
end

function Pandoc(doc)
  -- The generic converter may receive standard LaTeX \title metadata without
  -- a school overlay.  Preserve it as the thesis Chinese title rather than
  -- requiring every caller to duplicate it as cn_title.
  if meta_str(doc.meta, 'cn_title') == '' and meta_str(doc.meta, 'title') ~= '' then
    doc.meta.cn_title = doc.meta.title
  end
  -- The preprocessor carries project-specific English title commands through
  -- Pandoc as an ``english-title`` Div.  Consume it as metadata before
  -- frontmatter is constructed.
  local en_title = meta_str(doc.meta, 'en_title')
  if en_title == '' then
    for _, block in ipairs(doc.blocks) do
      local value = english_title_from_block(block)
      if value ~= '' then
        en_title = value
        doc.meta.en_title = pandoc.MetaInlines({ pandoc.Str(value) })
        break
      end
    end
  end
  local out = List:new()
  local last_was_pagebreak = false
  local chapter_no = 0
  local section_no = 0
  local subsection_no = 0
  local appendix_no = 0
  local ack_signature_inserted = false

  local function push(block)
    out:insert(block)
    if block.t == 'RawBlock' and block.format == 'openxml' and block.text:match('w:type="page"') then
      last_was_pagebreak = true
    else
      last_was_pagebreak = false
    end
  end

  local function ensure_pagebreak()
    if #out > 0 and not last_was_pagebreak then
      push(pagebreak())
    end
  end

  local function push_signature_line(text)
    if trim(text) ~= '' then
      push(styled_para(text, 'Signature Line'))
    end
  end

  local function flush_ack_signature()
    if ack_signature_inserted then
      return
    end
    if not meta_bool(doc.meta, 'ack_signature_enabled', true) then
      ack_signature_inserted = true
      return
    end
    local sign_name = meta_str(doc.meta, 'ack_signature_name')
    if sign_name == '' then
      sign_name = meta_str(doc.meta, 'author')
    end
    local sign_date = meta_str(doc.meta, 'ack_signature_date')
    if sign_date == '' then
      sign_date = meta_str(doc.meta, 'submit_date_cn')
    end
    if sign_name == '' and sign_date == '' then
      ack_signature_inserted = true
      return
    end
    inject_blank_lines(out, 2)
    push_signature_line('作者：' .. sign_name)
    push_signature_line('写作日期：' .. sign_date)
    ack_signature_inserted = true
  end

  -- Preserve a scope-bounded authored title page rather than duplicating
  -- it with the metadata-generated one. Match both actual titles before
  -- the first abstract/body chapter. Do not remove or merge source blocks.
  local authored_title_page = nil
  local authored_degree_present = false
  local declared_title_page_degree = meta_str(doc.meta, 'degree_type')
  local candidates = {}
  local expected_cn = meta_str(doc.meta, 'cn_title')
  for index, block in ipairs(doc.blocks) do
    if block.t == 'Header' and block.level == 1 then
      local title = trim(block.content)
      if is_cn_abstract(title) or is_en_abstract(title)
          or not (block.classes and block.classes:includes('unnumbered')) then break end
      if title == '扉页' or title:lower() == 'title page' then
        table.insert(candidates, index)
      end
    end
  end
  if #candidates == 1 and expected_cn ~= '' and en_title ~= '' then
    local index = candidates[1]
    local cn_match, en_match = false, false
    for j = index + 1, #doc.blocks do
      local item = doc.blocks[j]
      if item.t == 'Header' then break end
      if item.t == 'Para' then
        local value = trim(item.content)
        if declared_title_page_degree ~= '' and value == declared_title_page_degree then
          authored_degree_present = true
        end
        local cn = value:match('^中文题目：%s*(.+)$') or value:match('^中文题目:%s*(.+)$')
        local en = value:match('^英文题目：%s*(.+)$') or value:match('^英文题目:%s*(.+)$')
        if cn and trim(cn) == trim(expected_cn) then cn_match = true end
        if en and trim(en) == trim(en_title) then en_match = true end
      end
    end
    if cn_match and en_match then authored_title_page = index end
  end

  for _, b in ipairs(build_frontmatter(doc.meta, en_title, authored_title_page ~= nil)) do
    push(b)
  end

  local mode = 'normal'
  local inserted_toc = false
  local want_toc = meta_bool(doc.meta, 'insert_toc', true)
  local appendix_mode = false

  -- Pandoc's LaTeX reader consumes \tableofcontents. A fallback inserted
  -- before the first Heading 1 must not mistake pre-abstract declarative
  -- headings (title page, authorization, etc.) for the end of front matter.
  local last_abstract_index = 0
  for index, block in ipairs(doc.blocks) do
    if block.t == 'Header' and block.level == 1 then
      local title = trim(block.content)
      if is_cn_abstract(title) or is_en_abstract(title) then
        last_abstract_index = index
      end
    end
  end

  for block_index, block in ipairs(doc.blocks) do
    if mode == 'ack' and block.t == 'Header' then
      flush_ack_signature()
    end

    if english_title_from_block(block) ~= '' then
      -- Metadata-only command already consumed above.
    elseif block.t == 'RawBlock' and block.format == 'latex' and trim(block.text) == '\\appendix' then
      appendix_mode = true
    elseif block.t == 'Header' then
      local title = trim(block.content)
      local next_block = doc.blocks[block_index + 1]
      local unnumbered = block.classes and block.classes:includes('unnumbered')
      -- The TeX preprocessor emits an unnumbered bibliography section
      -- followed by exact entry sentinels. Pandoc can number its heading
      -- level relative to \chapter in this document; identify the structural
      -- list, not an arbitrary subsection with the same visible title.
      local legacy_bibliography = is_refs(title) and unnumbered and
        next_block and next_block.t == 'Para' and
        trim(next_block.content):match('^TJUFE_LABEL__[^%s]+__%s+%[%d+%]')
      if block_index == authored_title_page then
        mode = 'normal'
        ensure_pagebreak()
        push(clone_header_with_style(block, 'heading 1', block.content))
        if declared_title_page_degree ~= '' and not authored_degree_present then
          -- This value is from source/config, not an inferred school or degree.
          push(styled_para(declared_title_page_degree, 'Title Page Degree'))
        end
      elseif legacy_bibliography and block.level ~= 1 then
        mode = 'refs'
        appendix_mode = false
        ensure_pagebreak()
        local heading = pandoc.Header(1, block.content)
        heading.attr = styled_attr(block.attr, 'heading 1')
        push(heading)
        inject_blank_lines(out, 2)
      elseif block.level == 1 then
        if is_cn_abstract(title) then
          mode = 'cn_abstract'
          ensure_pagebreak()
          push(clone_header_with_style(block, 'Abstract Title CN', block.content))
          inject_blank_lines(out, 1)
        elseif is_en_abstract(title) then
          mode = 'en_abstract'
          ensure_pagebreak()
          push(clone_header_with_style(block, 'Abstract Title EN', block.content))
          inject_blank_lines(out, 1)
        elseif is_ack(title) then
          appendix_mode = false
          mode = 'ack'
          ack_signature_inserted = false
          ensure_pagebreak()
          push(clone_header_with_style(block, 'heading 1', block.content))
          inject_blank_lines(out, 2)
        elseif is_refs(title) then
          appendix_mode = false
          mode = 'refs'
          ensure_pagebreak()
          push(clone_header_with_style(block, 'heading 1', block.content))
          inject_blank_lines(out, 2)
        elseif is_research_outputs(title) then
          appendix_mode = false
          mode = 'research_outputs'
          ensure_pagebreak()
          push(clone_header_with_style(block, 'heading 1', block.content))
          inject_blank_lines(out, 2)
        elseif appendix_mode and not is_appendix(title) and block.classes and block.classes:includes('unnumbered') then
          -- A source-starred heading is not a new appendix or a new counter slot.
          -- Keep appendix mode for following genuinely numbered appendices.
          ensure_pagebreak()
          push(clone_header_with_style(block, 'heading 1', block.content))
          inject_blank_lines(out, 2)
        elseif appendix_mode or is_appendix(title) then
          mode = 'appendix'
          appendix_no = appendix_no + 1
          section_no = 0
          subsection_no = 0
          ensure_pagebreak()
          local appendix_label = string.char(string.byte('A') + appendix_no - 1)
          local appendix_title = title
          if is_appendix(title) then
            appendix_title = title:gsub('^附录[%sA-ZＡ-Ｚ]*[%s:：-]*', ''):gsub('^%s+', '')
          end
          push(clone_header_with_style(block, 'heading 1', prefixed_header_content(block, string.format('附录%s', appendix_label))))
          inject_blank_lines(out, 2)
        else
          if want_toc and not inserted_toc and block_index > last_abstract_index then
            ensure_pagebreak()
            push(styled_para('目 录', 'TOC Heading'))
            inject_blank_lines(out, 2)
            push(styled_para('__TJUFE_TOC_PLACEHOLDER__', 'Normal'))
            push(pagebreak())
            inserted_toc = true
          end
          mode = 'body'
          local unnumbered = block.classes and block.classes:includes('unnumbered')
          if unnumbered then
            ensure_pagebreak()
            push(clone_header_with_style(block, 'heading 1', block.content))
            inject_blank_lines(out, 2)
            goto next_block
          end
          chapter_no = chapter_no + 1
          section_no = 0
          subsection_no = 0
          ensure_pagebreak()
          push(clone_header_with_style(
            block, 'heading 1', prefixed_header_content(block, string.format('第%d章', chapter_no))
          ))
          inject_blank_lines(out, 2)
        end
      elseif block.level == 2 then
        local unnumbered = block.classes and block.classes:includes('unnumbered')
        if unnumbered then
          push(clone_header_with_style(block, 'heading 2', block.content))
          goto next_block
        end
        section_no = section_no + 1
        subsection_no = 0
        if mode == 'appendix' then
          push(clone_header_with_style(block, 'heading 2', prefixed_header_content(block, string.format('%s.%d', string.char(string.byte('A') + appendix_no - 1), section_no))))
        else
          push(clone_header_with_style(block, 'heading 2', prefixed_header_content(block, string.format('%d.%d', chapter_no, section_no))))
        end
        inject_blank_lines(out, 1)
      elseif block.level == 3 then
        local unnumbered = block.classes and block.classes:includes('unnumbered')
        if unnumbered then
          push(clone_header_with_style(block, 'heading 3', block.content))
          goto next_block
        end
        subsection_no = subsection_no + 1
        if mode == 'appendix' then
          push(clone_header_with_style(block, 'heading 3', prefixed_header_content(block, string.format('%s.%d.%d', string.char(string.byte('A') + appendix_no - 1), section_no, subsection_no))))
        else
          push(clone_header_with_style(block, 'heading 3', prefixed_header_content(block, string.format('%d.%d.%d', chapter_no, section_no, subsection_no))))
        end
      else
        push(block)
      end
    elseif block.t == 'Para' then
      local text = trim(block.content)
      if mode == 'cn_abstract' then
        if starts_with(text, '关键词') then
          inject_blank_lines(out, 1)
          push(clone_para_with_style(block, 'Keywords Line CN'))
        else
          push(clone_para_with_style(block, 'Abstract Body CN'))
        end
      elseif mode == 'en_abstract' then
        local lower = text:lower()
        if lower:match('^keywords%s*[:：]') or lower:match('^key%s+words%s*[:：]') then
          inject_blank_lines(out, 1)
          push(clone_para_with_style(block, 'Keywords Line EN'))
        else
          push(clone_para_with_style(block, 'Abstract Body EN'))
        end
      elseif mode == 'ack' then
        push(clone_para_with_style(block, 'Acknowledgements Body'))
      elseif mode == 'refs' then
        push(clone_para_with_style(block, 'Bibliography'))
      elseif mode == 'research_outputs' then
        push(clone_para_with_style(block, 'Bibliography'))
      else
        push(block)
      end
    else
      push(block)
    end
    ::next_block::
  end

  if mode == 'ack' then
    flush_ack_signature()
  end

  return pandoc.Pandoc(out, doc.meta)
end
