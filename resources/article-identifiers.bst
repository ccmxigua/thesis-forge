% Fixed read-only export used only on a private snapshot. No formatting rules.
ENTRY {
  eid article-number articleno pages number issue xdata xref location address
  article_number articlenumber article-no article_no page pagefirst page-first page_first
} {} {}
FUNCTION {emit} { duplicate$ empty$ { pop$ } { write$ } if$ "|" write$ }
% A single diagnostic column keeps the normal record short. Report the
% original key even if its value is empty. Do not promote it to a valid field.
FUNCTION {flag} { swap$ missing$ 'pop$ { write$ " " write$ } if$ }
% Leave traditional exports alone. A mixed database may need the
% publication place of a book in addition to the report or thesis.
INTEGERS { mixed }
FUNCTION {detect.mixed} {
  type$ "thesis" = { #1 'mixed := } 'skip$ if$
  type$ "report" = { #1 'mixed := } 'skip$ if$
  type$ "patent" = { #1 'mixed := } 'skip$ if$
}
FUNCTION {emit.place} {
  mixed { location empty$ { "||" write$ } { location emit address emit } if$ } 'skip$ if$
}
FUNCTION {record} {
  cite$ emit type$ emit
  eid emit article-number emit articleno emit
  pages emit number emit issue emit xdata emit crossref emit xref emit
  article_number "article_number" flag articlenumber "articlenumber" flag
  article-no "article-no" flag article_no "article_no" flag
  page "page" flag pagefirst "pagefirst" flag
  page-first "page-first" flag page_first "page_first" flag
  "|" write$
  type$ "thesis" = 'emit.place 'skip$ if$
  type$ "report" = 'emit.place 'skip$ if$
  type$ "book" = 'emit.place 'skip$ if$
  newline$
}
FUNCTION {article} { }
FUNCTION {book} { }
FUNCTION {inbook} { }
FUNCTION {incollection} { }
FUNCTION {inproceedings} { }
FUNCTION {conference} { }
FUNCTION {online} { }
FUNCTION {misc} { }
FUNCTION {manual} { }
FUNCTION {thesis} { }
FUNCTION {report} { }
FUNCTION {patent} { }
FUNCTION {phdthesis} { }
FUNCTION {mastersthesis} { }
FUNCTION {proceedings} { }
FUNCTION {techreport} { }
FUNCTION {unpublished} { }
READ
ITERATE {detect.mixed}
ITERATE {record}
