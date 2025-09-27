from dataclasses import dataclass
from enum import Enum


# All comments are in English per user's preference.


@dataclass(frozen=True, slots=True)
class Address:
    """Basic structure for an address."""

    line1: str
    city: str
    state: str
    zip: str
    zip4: str | None = None

    def full_zip(self) -> str:
        """Return ZIP or ZIP+4 in 5-4 format."""
        return f"{self.zip}-{self.zip4}" if self.zip4 else self.zip


@dataclass(frozen=True, slots=True)
class Mailbox:
    """Complete ATMB information for a mailbox."""

    name: str
    address: Address
    link: str
    price: str


class YesOrNo(str, Enum):
    N = "N"
    Y = "Y"

    @staticmethod
    def parse(v: str) -> "YesOrNo":
        lv = v.strip().lower()
        match lv:
            case "y":
                return YesOrNo.Y
            case "n" | "":
                # Default to N when field is missing or empty
                return YesOrNo.N
            case _:
                raise ValueError(v)


class Rdi(str, Enum):
    Residential = "Residential"
    Commercial = "Commercial"
    Unknown = "Unknown"

    @staticmethod
    def parse(v: str) -> "Rdi":
        lv = v.strip().lower()
        match lv:
            case "residential":
                return Rdi.Residential
            case "commercial":
                return Rdi.Commercial
            case "":
                return Rdi.Unknown
            case _:
                raise ValueError(v)


@dataclass(slots=True)
class AdditionalInfo:
    """Extra info for an address fetched from Smarty."""

    cmra: YesOrNo
    rdi: Rdi

    def is_cmra(self) -> bool:
        return self.cmra == YesOrNo.Y

    def is_residential(self) -> bool:
        return self.rdi == Rdi.Residential


@dataclass(slots=True)
class Record:
    """Final record to be persisted in CSV."""

    name: str
    street: str
    city: str
    state: str
    zip: str
    price: str
    link: str
    rdi: Rdi
    cmra: YesOrNo
    is_retry_result: bool = (
        False  # Whether this result came from retry with cleaned address
    )

    @staticmethod
    def from_mailbox_and_info(
        mailbox: Mailbox, info: AdditionalInfo, is_retry_result: bool = False
    ) -> "Record":
        return Record(
            zip=mailbox.address.full_zip(),
            name=mailbox.name,
            street=mailbox.address.line1,
            city=mailbox.address.city,
            state=mailbox.address.state,
            price=mailbox.price,
            link=mailbox.link,
            rdi=info.rdi,
            cmra=info.cmra,
            is_retry_result=is_retry_result,
        )
