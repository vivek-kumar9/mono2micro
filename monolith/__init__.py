"""Sample e-commerce Flask monolith that the tool migrates.

Bounded contexts (see ``eval/ground_truth.json``):
    Platform (shared kernel) : config, db, models, app
    Users/Auth               : auth, users
    Catalog                  : discovery, rating
    Inventory                : inventory
    Orders                   : orders, basket, logistics
    Payments                 : payments
    Notifications            : notifications

Modules import across these contexts, and Orders reaches most of them, so clustering the
dependency graph isn't trivial.
"""
