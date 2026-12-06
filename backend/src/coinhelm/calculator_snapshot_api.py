"""One read-only UI operation; no trading/cache admission path."""
import math
from fastapi import APIRouter, Request, HTTPException, Query
from .auth import CurrentUser
from .calculator import CalculatorService
from .repositories import CalculatorOrderRepository, GridRepository
from .exchange.bybit import BybitError
from .dashboard import ExchangeConnectionError

router=APIRouter()


@router.get('/calculator/snapshot')
def calculator_snapshot(request: Request, user: CurrentUser, symbol: str=Query(min_length=3,max_length=30)):
    from .api import _scoped_profiles
    state=request.app.state
    try:
        return CalculatorService(_scoped_profiles(request),state.security,state.config.exchange,
            CalculatorOrderRepository(state.database),GridRepository(state.database)).ui_snapshot(str(user['id']),symbol)
    except (ValueError,ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc
    except BybitError as exc:
        headers={'Retry-After':str(max(1,math.ceil(exc.retry_after_seconds or 2)))} if exc.rate_limited else None
        raise HTTPException(status_code=429 if exc.rate_limited else 502,detail=str(exc),headers=headers) from exc
