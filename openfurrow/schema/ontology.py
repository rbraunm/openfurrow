# SPDX-License-Identifier: Apache-2.0
"""A term of a public ontology, so that what one trial rates can be matched with another's."""

from __future__ import annotations

import re
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Ontology(str, Enum):
  """The ontologies a rating's term may come from."""

  cropOntology = "cropOntology"
  agronomyOntology = "agronomyOntology"
  plantTrait = "plantTrait"
  plantOntology = "plantOntology"


# Each ontology writes its identifiers one way; a term of one is never read as another's.
identifierPatterns: dict[Ontology, re.Pattern[str]] = {
  Ontology.cropOntology: re.compile(r"^CO_\d{3}:\d{7}$"),
  Ontology.agronomyOntology: re.compile(r"^AGRO:\d{8}$"),
  Ontology.plantTrait: re.compile(r"^TO:\d{7}$"),
  Ontology.plantOntology: re.compile(r"^PO:\d{7}$"),
}
identifierShapes: dict[Ontology, str] = {
  Ontology.cropOntology: "CO_321:0000020",
  Ontology.agronomyOntology: "AGRO:00000002",
  Ontology.plantTrait: "TO:0000207",
  Ontology.plantOntology: "PO:0000003",
}
addresses: dict[Ontology, str] = {
  Ontology.cropOntology: "https://cropontology.org/term/{identifier}",
  Ontology.agronomyOntology: "http://purl.obolibrary.org/obo/{obo}",
  Ontology.plantTrait: "http://purl.obolibrary.org/obo/{obo}",
  Ontology.plantOntology: "http://purl.obolibrary.org/obo/{obo}",
}


class OntologyTerm(BaseModel):
  """What a rating measures, as a public ontology names it: kept as the ontology writes it, never guessed at."""

  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  ontology: Ontology
  identifier: str = Field(min_length=1, description="The term's identifier, as the ontology writes it, e.g. 'TO:0000207'.")
  label: str = Field(min_length=1, description="The ontology's own label for the term, e.g. 'plant height'.")
  release: str | None = Field(default=None, min_length=1, description="The ontology's release the term was taken from, where it is known.")

  @model_validator(mode="after")
  def identifierIsOfItsOntology(self) -> OntologyTerm:
    pattern = identifierPatterns[self.ontology]
    if not pattern.match(self.identifier):
      raise ValueError(f"'{self.identifier}' is not an identifier of the {self.ontology.value}, which writes them like "
                       f"'{identifierShapes[self.ontology]}'")
    return self

  @property
  def address(self) -> str:
    """Where the term is published."""
    return addresses[self.ontology].format(identifier=self.identifier, obo=self.identifier.replace(":", "_"))
