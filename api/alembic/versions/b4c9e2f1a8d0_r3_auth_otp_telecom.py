"""R3 auth, OTP challenges, and telecom audit schema

Revision ID: b4c9e2f1a8d0
Revises: e828a0f0f6cc
Create Date: 2026-12-29 11:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b4c9e2f1a8d0'
down_revision: Union[str, Sequence[str], None] = 'e828a0f0f6cc'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema for Hahlou v2 R3 (auth, OTP challenges, telecom & audit)."""
    # Users: optional updated_at timestamp
    with op.batch_alter_table('users') as batch_op:
        batch_op.add_column(sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True))

    # Devices
    op.create_table(
        'devices',
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('user_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('platform', sa.String(length=20), nullable=False),
        sa.Column('device_fingerprint', sa.String(length=128), nullable=False),
        sa.Column('attestation_key_id', sa.String(length=256), nullable=True),
        sa.Column('push_token', sa.String(length=512), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_devices_user_id'), 'devices', ['user_id'], unique=False)
    op.create_index(op.f('ix_devices_device_fingerprint'), 'devices', ['device_fingerprint'], unique=False)

    # Refresh Tokens
    op.create_table(
        'refresh_tokens',
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('user_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('device_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('family_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('rotated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_refresh_tokens_user_id'), 'refresh_tokens', ['user_id'], unique=False)
    op.create_index(op.f('ix_refresh_tokens_family_id'), 'refresh_tokens', ['family_id'], unique=False)
    op.create_index(op.f('ix_refresh_tokens_token_hash'), 'refresh_tokens', ['token_hash'], unique=True)

    # OTP Challenges
    op.create_table(
        'otp_challenges',
        sa.Column('id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            'purpose',
            sa.Enum('login', 'caller_challenge', 'trusted_circle_verify', name='otppurpose'),
            nullable=False,
        ),
        sa.Column('phone_e164', sa.String(length=20), nullable=False),
        sa.Column('code_hmac', sa.String(length=64), nullable=False),
        sa.Column('user_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('session_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
        sa.Column('resend_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('delivery_status', sa.String(length=32), server_default='pending', nullable=False),
        sa.Column('dlt_template_id', sa.String(length=64), nullable=True),
        sa.Column('provider_message_id', sa.String(length=128), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_sent_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['session_id'], ['telephony_sessions.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_otp_challenges_phone_e164'), 'otp_challenges', ['phone_e164'], unique=False)
    op.create_index(op.f('ix_otp_challenges_session_id'), 'otp_challenges', ['session_id'], unique=False)

    # Telephony Sessions: carrier / STIR-SHAKEN metadata
    with op.batch_alter_table('telephony_sessions') as batch_op:
        batch_op.add_column(sa.Column('carrier_call_id', sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column('stir_shaken_attestation', sa.String(length=8), nullable=True))
        batch_op.add_column(sa.Column('forwarding_diversion', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('metadata_json', sa.JSON(), nullable=True))
        batch_op.create_index(op.f('ix_telephony_sessions_carrier_call_id'), ['carrier_call_id'], unique=False)

    # Audio Scans: tenant ownership
    with op.batch_alter_table('audio_scans') as batch_op:
        batch_op.add_column(sa.Column('user_id', sa.Uuid(as_uuid=True), nullable=True))
        batch_op.create_foreign_key(
            'fk_audio_scans_user_id_users',
            'users',
            ['user_id'],
            ['id'],
            ondelete='SET NULL',
        )
        batch_op.create_index(op.f('ix_audio_scans_user_id'), ['user_id'], unique=False)

    # Audit Events: nullable scan_id + user_id + session_id
    with op.batch_alter_table('audit_events') as batch_op:
        batch_op.alter_column('scan_id', existing_type=sa.Uuid(as_uuid=True), nullable=True)
        batch_op.add_column(sa.Column('user_id', sa.Uuid(as_uuid=True), nullable=True))
        batch_op.add_column(sa.Column('session_id', sa.Uuid(as_uuid=True), nullable=True))
        batch_op.create_foreign_key(
            'fk_audit_events_user_id_users',
            'users',
            ['user_id'],
            ['id'],
            ondelete='SET NULL',
        )
        batch_op.create_foreign_key(
            'fk_audit_events_session_id_telephony_sessions',
            'telephony_sessions',
            ['session_id'],
            ['id'],
            ondelete='CASCADE',
        )
        batch_op.create_index(op.f('ix_audit_events_user_id'), ['user_id'], unique=False)
        batch_op.create_index(op.f('ix_audit_events_session_id'), ['session_id'], unique=False)


def downgrade() -> None:
    """Downgrade R3 auth, OTP challenges, and telecom audit changes."""
    with op.batch_alter_table('audit_events') as batch_op:
        batch_op.drop_index(op.f('ix_audit_events_session_id'))
        batch_op.drop_index(op.f('ix_audit_events_user_id'))
        batch_op.drop_constraint('fk_audit_events_session_id_telephony_sessions', type_='foreignkey')
        batch_op.drop_constraint('fk_audit_events_user_id_users', type_='foreignkey')
        batch_op.drop_column('session_id')
        batch_op.drop_column('user_id')

    with op.batch_alter_table('audio_scans') as batch_op:
        batch_op.drop_index(op.f('ix_audio_scans_user_id'))
        batch_op.drop_constraint('fk_audio_scans_user_id_users', type_='foreignkey')
        batch_op.drop_column('user_id')

    with op.batch_alter_table('telephony_sessions') as batch_op:
        batch_op.drop_index(op.f('ix_telephony_sessions_carrier_call_id'))
        batch_op.drop_column('metadata_json')
        batch_op.drop_column('forwarding_diversion')
        batch_op.drop_column('stir_shaken_attestation')
        batch_op.drop_column('carrier_call_id')

    op.drop_index(op.f('ix_otp_challenges_session_id'), table_name='otp_challenges')
    op.drop_index(op.f('ix_otp_challenges_phone_e164'), table_name='otp_challenges')
    op.drop_table('otp_challenges')

    op.drop_index(op.f('ix_refresh_tokens_token_hash'), table_name='refresh_tokens')
    op.drop_index(op.f('ix_refresh_tokens_family_id'), table_name='refresh_tokens')
    op.drop_index(op.f('ix_refresh_tokens_user_id'), table_name='refresh_tokens')
    op.drop_table('refresh_tokens')

    op.drop_index(op.f('ix_devices_device_fingerprint'), table_name='devices')
    op.drop_index(op.f('ix_devices_user_id'), table_name='devices')
    op.drop_table('devices')

    with op.batch_alter_table('users') as batch_op:
        batch_op.drop_column('updated_at')

    bind = op.get_bind()
    if bind.dialect.name == 'postgresql':
        sa.Enum(name='otppurpose').drop(bind, checkfirst=True)
