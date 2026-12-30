# Where the style files come from

The style files belong to their authors and keep their own licences. They are here so a paper builds without extra steps.
Always download the newest version from the conference before you submit.

| Folder | Format | Source |
|---|---|---|
| `cvpr` | CVPR 2027 | github.com/cvpr-org/author-kit |
| `icvgip` | ICVGIP 2026 | icvgip.in/2026 |
| `icra` | ICRA / IROS | ras.papercept.net |
| `ieee` | IEEE conference | ctan.org/pkg/ieeetran |
| `ieee_journal` | IEEE journal | ctan.org/pkg/ieeetran |
| `neurips` | NeurIPS 2026 | neurips.cc |
| `icml` | ICML 2026 | icml.cc |
| `iclr` | ICLR 2027 | github.com/ICLR/Master-Template |
| `acl` | ACL / EMNLP | github.com/acl-org/acl-style-files |
| `lncs` | Springer LNCS | ctan.org/pkg/llncs |
| `acm` | ACM conference | ctan.org/pkg/acmart |
| `elsevier` | Elsevier journal | ctan.org/pkg/elsarticle |
| `plain` | Plain article | built in |

One change was made: in `icvgip/acmart.cls` the package hyperxmp is loaded after hyperref, as newer versions of the file do.
Without it the format does not build with a new LaTeX.
