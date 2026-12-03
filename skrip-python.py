import re
from copy import deepcopy
import docx
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm

INPUT_DOCX = "The_Art_of_Unix_Programming_A5_Draft_backup.docx"
OUTPUT_DOCX = "The_Art_of_Unix_Programming_A5_Draft_rapih.docx"
FIRST_LINE_INDENT_CM = 1.0  # Ubah ke 1.27 jika ingin 0.5 inci


def get_first_run_font_pt(para):
    for run in para.runs:
        text = run.text.strip()
        if text and run.font.size is not None:
            return run.font.size.pt
    # Cek style jika tidak ada ukuran eksplisit di run
    if para.style and para.style.font and para.style.font.size is not None:
        return para.style.font.size.pt
    return None


def ensure_footnotes_part(doc):
    fn_part = getattr(doc.part, "footnotes_part", None)
    if fn_part is not None and hasattr(fn_part, "element"):
        return fn_part.element

    for rel in doc.part.rels.values():
        if "footnotes" in rel.reltype:
            target = rel.target_part
            if hasattr(target, "element"):
                return target.element
            el = parse_xml(target.blob)
            target.element = el
            return el

    from docx.opc.packuri import PackURI
    from docx.opc.part import XmlPart

    fn_xml_str = (
        f'<w:footnotes {nsdecls("w")}>'
        '<w:footnote w:type="separator" w:id="-1">'
        "<w:p><w:r><w:separator/></w:r></w:p>"
        "</w:footnote>"
        '<w:footnote w:type="continuationSeparator" w:id="0">'
        "<w:p><w:r><w:continuationSeparator/></w:r></w:p>"
        "</w:footnote>"
        "</w:footnotes>"
    )
    fn_el = parse_xml(fn_xml_str)
    partname = PackURI("/word/footnotes.xml")
    content_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"
    new_part = XmlPart(partname, content_type, fn_el, doc.part.package)
    rel_type = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes"
    doc.part.relate_to(new_part, rel_type)
    return new_part.element

def get_next_footnote_id(footnotes_el):
    existing_ids = []
    for fn in footnotes_el.findall(qn("w:footnote")):
        val = fn.get(qn("w:id"))
        if val is not None:
            try:
                existing_ids.append(int(val))
            except ValueError:
                pass
    return (max(existing_ids) + 1) if existing_ids else 1


def create_footnote_element(fn_id, fn_text):
    fn_el = OxmlElement("w:footnote")
    fn_el.set(qn("w:id"), str(fn_id))

    p = OxmlElement("w:p")
    pPr = OxmlElement("w:pPr")
    pStyle = OxmlElement("w:pStyle")
    pStyle.set(qn("w:val"), "FootnoteText")
    pPr.append(pStyle)
    p.append(pPr)

    # Marker nomor di awal footnote
    r_ref = OxmlElement("w:r")
    rPr_ref = OxmlElement("w:rPr")
    rStyle = OxmlElement("w:rStyle")
    rStyle.set(qn("w:val"), "FootnoteReference")
    rPr_ref.append(rStyle)
    r_ref.append(rPr_ref)
    r_ref.append(OxmlElement("w:footnoteRef"))
    p.append(r_ref)

    # Spasi + isi catatan kaki (8 pt)
    r_txt = OxmlElement("w:r")
    rPr_txt = OxmlElement("w:rPr")
    sz = OxmlElement("w:sz")
    sz.set(qn("w:val"), "16")  # 8 pt = 16 half-points
    szCs = OxmlElement("w:szCs")
    szCs.set(qn("w:val"), "16")
    rPr_txt.append(sz)
    rPr_txt.append(szCs)
    r_txt.append(rPr_txt)

    t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = " " + fn_text
    r_txt.append(t)
    p.append(r_txt)

    fn_el.append(p)
    return fn_el


def create_footnote_reference_run(fn_id):
    r = OxmlElement("w:r")
    rPr = OxmlElement("w:rPr")
    rStyle = OxmlElement("w:rStyle")
    rStyle.set(qn("w:val"), "FootnoteReference")
    rPr.append(rStyle)
    r.append(rPr)

    fn_ref = OxmlElement("w:footnoteReference")
    fn_ref.set(qn("w:id"), str(fn_id))
    r.append(fn_ref)
    return r


def replace_superscript_number_in_range(paras, start_idx, end_idx, target_num, fn_id):
    """Cari run superscript yang cocok dengan target_num di rentang paragraf sebelum footnote."""
    for p_idx in range(end_idx - 1, start_idx - 1, -1):
        p = paras[p_idx]
        for run in p._p.findall(qn("w:r")):
            rPr = run.find(qn("w:rPr"))
            vert = rPr.find(qn("w:vertAlign")) if rPr is not None else None
            is_sup = (vert is not None and vert.get(qn("w:val")) == "superscript")
            if not is_sup:
                continue
            full_run_text = "".join(t.text or "" for t in run.findall(qn("w:t")))
            if full_run_text.strip() == target_num:
                parent = run.getparent()
                idx_in_parent = list(parent).index(run)
                parent.remove(run)
                parent.insert(idx_in_parent, create_footnote_reference_run(fn_id))
                return True
    return False


def main():
    doc = docx.Document(INPUT_DOCX)
    footnotes_el = ensure_footnotes_part(doc)
    next_id = get_next_footnote_id(footnotes_el)

    paras = doc.paragraphs
    fn_pattern = re.compile(r"^\s*(\d{1,3})\.\s+(.+)$", re.DOTALL)

    # 1. Rapikan first-line indent pada paragraf utama (9.5 pt)
    for p in paras:
        pt = get_first_run_font_pt(p)
        if pt is not None and 9.4 <= pt <= 9.6:
            p.paragraph_format.first_line_indent = Cm(FIRST_LINE_INDENT_CM)

    # 2. Konversi paragraf catatan kaki (8 pt) ke footnote XML
    converted = 0
    skipped = 0
    for idx in range(len(paras) - 1, -1, -1):
        p = paras[idx]
        pt = get_first_run_font_pt(p)
        if pt is not None and 7.9 <= pt <= 8.1:
            raw_text = p.text.strip()
            m = fn_pattern.match(raw_text)
            if m:
                fn_num = m.group(1)
                fn_body = m.group(2).strip()
                search_start = max(0, idx - 15)

                if replace_superscript_number_in_range(paras, search_start, idx, fn_num, next_id):
                    footnotes_el.append(create_footnote_element(next_id, fn_body))
                    next_id += 1
                    # Hapus paragraf catatan kaki lama dari body XML
                    p._element.getparent().remove(p._element)
                    converted += 1
                else:
                    skipped += 1

    doc.save(OUTPUT_DOCX)
    print(f"Selesai! Footnote dipindahkan: {converted}, terlewat (cek manual): {skipped}")
    print(f"Disimpan ke: {OUTPUT_DOCX}")


if __name__ == "__main__":
    main()