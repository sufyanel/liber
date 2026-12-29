from . import product_label_layout_ext
from . import product_product_ext
from . import sale_order_ext
from . import report_description
# account_move_line_ext (discount allocation recursion fix) is not needed in Odoo 20:
# the standard compute now only assigns the lines it is asked to compute.
