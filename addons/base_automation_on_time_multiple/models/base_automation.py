from collections import defaultdict
from odoo import api, fields, models

class BaseAutomation(models.Model):
    _inherit = "base.automation"

    batch_on_time = fields.Boolean(
        string="Batch on time-based runs",
        help="Batch records and execute action just once",
    )

    def _process(self, records, domain_post=None):
        # Collect self and records, in context
        if self.env.context.get("batch_on_time") and not self.env.context.get("batch_finalize"):
            collector = self.env.context.get("batch_collector")
            if collector is not None and records:
                # Pass records.ids here, instead of records.
                # For some reason I do not think that storing an unknown
                # number of records in context would be a smart thing to do
                collector.setdefault(self.id, set()).update(records.ids)
            return

        # Collection done, process
        if self.env.context.get("batch_finalize"):
            if not records:
                return
            #  Here we actually do anything that happens in core.
            # The only difference is that we pass all records in active_ids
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
            try:
                action_server.sudo().with_context(**ctx).run()
            except Exception as e:
                    self._add_postmortem_action(e)
                    raise e
            return

        # For all other conditions, skip override
        return super()._process(records, domain_post=domain_post)

    @api.model
    def _check(self, automatic=False, use_new_cursor=False):
        # In core, _check looks for trigger==on_time automation actions.
        # Here, look for these ones, with the addition of batch_on_time field
        has_batch = bool(self.with_context(active_test=True).search(
            [("trigger", "=", "on_time"), ("batch_on_time", "=", True)],
            limit=1
        ))
        if not has_batch:
            # If none is found then, continue normally
            return super()._check(automatic=automatic, use_new_cursor=use_new_cursor)
        # init an object that would hold each self and ids of the records selected
        # by the automation conditions
        # This is filled in _process. 
        collector = defaultdict(set)
        # We super here, passing context keys that hold the collector object,
        # and a flag that notifies _process to not do anything but store values
        # in the collector object
        res = super(
            BaseAutomation,
            self.with_context(batch_on_time=True, batch_collector=collector)
        )._check(automatic=automatic, use_new_cursor=use_new_cursor)
        # At this point the collector object is either Null (no batch_on_time), or
        # holds all these records (i.e., batch) that should be run by this self.
        for action_id, ids in collector.items():
            if not ids:
                continue
            action = self.browse(action_id).sudo()
            recs = action.env[action.model_name].browse(list(ids))
            # Tell _process to stop collecting, and actually process
            # the action
            action.with_context(batch_finalize=True, __action_done={})._process(recs)
        # mimic exactly what happens in base.automation core
        if automatic:
            self._cr.commit()
        return res
