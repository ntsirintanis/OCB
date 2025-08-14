# -*- coding: utf-8 -*-
from collections import defaultdict
from odoo import api, fields, models

class BaseAutomation(models.Model):
    _inherit = "base.automation"

    batch_on_time = fields.Boolean(
        string="Batch on time-based runs",
        help="Collect all due records during the cron pass and run the action once over the batch.",
    )

    def _process(self, records, domain_post=None):
        """Batch-aware _process without chunking or helpers.
        - Collection phase (context has batch_on_time and not batch_finalize): collect ids and return.
        - Finalize phase (context has batch_finalize): write date_action_last and run action once with all records.
        - Otherwise: default behavior.
        """
        # Collection phase: called by native _check(record) per-record
        if self.env.context.get("batch_on_time") and not self.env.context.get("batch_finalize"):
            collector = self.env.context.get("batch_collector")
            if collector is not None and records:
                collector.setdefault(self.id, set()).update(records.ids)
            return

        # Finalize phase: single run over the accumulated records
        if self.env.context.get("batch_finalize"):
            if not records:
                return
            if "date_action_last" in records._fields:
                records.write({"date_action_last": fields.Datetime.now()})
            action_server = self.action_server_id
            if not action_server:
                return
            ctx = {
                "active_model": records._name,
                "active_ids": records.ids,
                "active_id": records.ids and records.ids[0] or False,
                "domain_post": domain_post,
            }
            action_server.sudo().with_context(**ctx).run()
            return

        # Default non-batch behavior
        return super()._process(records, domain_post=domain_post)

    @api.model
    def _check(self, automatic=False, use_new_cursor=False):
        """Wrap the cron pass: collect first, then finalize per action."""
        has_batch = bool(self.with_context(active_test=True).search(
            [("trigger", "=", "on_time"), ("batch_on_time", "=", True)],
            limit=1
        ))
        if not has_batch:
            return super()._check(automatic=automatic, use_new_cursor=use_new_cursor)

        collector = defaultdict(set)

        # 1) Collection: call native logic while _process() only collects IDs
        res = super(
            BaseAutomation,
            self.with_context(batch_on_time=True, batch_collector=collector)
        )._check(automatic=automatic, use_new_cursor=use_new_cursor)

        # 2) Finalize: run once per action with the full recordset
        for action_id, ids in collector.items():
            if not ids:
                continue
            action = self.browse(action_id).sudo()
            recs = action.env[action.model_name].browse(list(ids))
            action.with_context(batch_finalize=True, __action_done={})._process(recs)

        if automatic:
            self._cr.commit()
        return res
