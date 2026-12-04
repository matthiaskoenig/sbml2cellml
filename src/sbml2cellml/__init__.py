"""sbml2cellml - conversion between SBML and CellML.

The two conversions are imported when they are first used (`__getattr__`),
so the rust converters (`sbml2cellml.rust`) are imported without libsbml and
libcellml: the wheels of libcellml link `libxml2.so.2`, which ubuntu 26.04
does not ship, and the rust converters need neither library.
"""

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sbml2cellml.cellml2sbml import convert_cellml2sbml
    from sbml2cellml.sbml2cellml import convert_sbml2cellml

# the package does not configure logging, see `sbml2cellml.log`
logging.getLogger(__name__).addHandler(logging.NullHandler())

__author__ = "Matthias Koenig"
__version__ = "0.6.1"

program_name: str = "sbml2cellml"

__all__ = ["convert_cellml2sbml", "convert_sbml2cellml"]


def __getattr__(name: str) -> Any:
    """Import a conversion of the package when it is first used.

    Args:
        name: the name of the attribute.

    Returns:
        `convert_cellml2sbml` or `convert_sbml2cellml`.

    Raises:
        AttributeError: for any other name.
    """
    if name == "convert_cellml2sbml":
        from sbml2cellml.cellml2sbml import convert_cellml2sbml

        return convert_cellml2sbml
    if name == "convert_sbml2cellml":
        from sbml2cellml.sbml2cellml import convert_sbml2cellml

        return convert_sbml2cellml
    raise AttributeError(f"module 'sbml2cellml' has no attribute '{name}'")
