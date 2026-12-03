"""Statistics over a TransactionFilter plus a period (SPEC §6.3).

Every function leaves out internal transfers. Amounts are measured in one direction
(expenses or income) and are net: a refund lowers the expenses it belongs to.
"""
