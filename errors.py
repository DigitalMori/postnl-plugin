from app.core.exceptions import BusinessRuleViolationError, DomainValidationError, EntityNotFoundError


class PostNLNotConfiguredError(BusinessRuleViolationError):
    pass


class PostNLShipmentError(DomainValidationError):
    pass


class PostNLShipmentNotFoundError(EntityNotFoundError):
    pass
