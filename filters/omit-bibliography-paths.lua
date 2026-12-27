-- convert.sh installs this filter last, only when it supplied citeproc inputs.
-- Their private paths remain in the conversion receipt. DOCX writers may copy
-- scalar metadata into docProps/custom.xml even after rendering the references.
function Meta(meta)
  meta.bibliography = nil
  meta.csl = nil
  return meta
end
