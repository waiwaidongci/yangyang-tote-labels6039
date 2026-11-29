CREATE INDEX labels_batch_model ON labels (batch_id, gun_model);
CREATE INDEX scan_events_batch_seq ON scan_events (batch_id, seq);
CREATE INDEX scan_events_latest ON labels (batch_id, latest_scan_event);
CREATE INDEX evaluations_batch_recent ON evaluations (batch_id, created_at DESC, id DESC);
CREATE INDEX releases_active ON releases (batch_id, version DESC) WHERE state IN ('active','suspended');
CREATE INDEX citations_event ON release_citations (event_seq);
CREATE INDEX reprints_label ON reprint_orders (label_id, created_at DESC);
CREATE INDEX label_events_label ON label_events (label_id, id DESC);
CREATE INDEX audit_resource ON audit_events (resource, id DESC);
