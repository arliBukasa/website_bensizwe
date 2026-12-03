import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Marque le modèle et les fiches d'évaluation du formateur existantes : leurs réponses
    deviennent réservées au groupe Formation : Direction. Aucune donnée supprimée."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    surveys = env['website.training'].with_context(active_test=False).search([]).mapped('trainer_survey_id')
    template = env.ref('website_bensizwe.survey_trainer_evaluation_template', raise_if_not_found=False)
    if template:
        surveys |= template
    surveys.with_context(active_test=False).write({'is_trainer_evaluation': True})
    _logger.info("website_bensizwe 2.13 : %s fiche(s) d'évaluation du formateur marquée(s)", len(surveys))

    # Les nouveaux utilisateurs internes ne reçoivent plus « Sondages » par défaut (le module survey
    # l'ajoute à base.default_user) : sinon ils verraient les réponses aux évaluations du formateur.
    # Les utilisateurs existants ne sont pas modifiés.
    default_user = env.ref('base.default_user', raise_if_not_found=False)
    if default_user:
        default_user.write({'groups_id': [
            (3, env.ref('survey.group_survey_manager').id),
            (3, env.ref('survey.group_survey_user').id),
        ]})
        _logger.info("website_bensizwe 2.13 : droits Sondages retirés du modèle d'utilisateur par défaut")
