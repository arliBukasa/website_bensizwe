# -*- coding: utf-8 -*-
from werkzeug.exceptions import Forbidden
from werkzeug.urls import url_encode

from odoo import http
from odoo.exceptions import UserError
from odoo.http import request

from odoo.addons.survey.controllers.main import Survey

from ..models.evaluation import EVALUATION_KINDS, EvaluationUnavailable


class TrainingEvaluationController(http.Controller):

    @http.route('/my/formation/<int:registration_id>/evaluation/<string:kind>',
                type='http', auth='user', website=True, methods=['GET'])
    def training_evaluation_start(self, registration_id, kind, **kw):
        """Ouvre l'évaluation du formateur ou le quiz pour le participant connecté.

        Contrôles côté serveur : l'inscription appartient à l'utilisateur et est confirmée
        (participant). La réponse est créée en sudo, liée au partenaire de l'utilisateur ;
        le contrôleur Sondages refuse ensuite tout autre utilisateur (answer_wrong_user)."""
        detail_url = '/my/formation/%s' % registration_id
        if kind not in EVALUATION_KINDS:
            return request.redirect('/my/formations')
        registration = request.env['website.training.registration'].sudo().browse(registration_id).exists()
        if not registration or registration.user_id != request.env.user:
            return request.redirect('/my/formations')
        try:
            answer = registration._get_evaluation_answer(kind)
        except EvaluationUnavailable as e:
            return request.redirect('%s?%s' % (detail_url, url_encode({'eval_message': e.code})))
        except UserError:
            return request.redirect('%s?%s' % (detail_url, url_encode({'eval_message': 'unavailable'})))
        return request.redirect(answer.get_start_url())


class SurveyTrainingEvaluation(Survey):

    def _prepare_retry_additional_values(self, answer):
        values = super()._prepare_retry_additional_values(answer)
        if answer.training_registration_id:
            values['training_registration_id'] = answer.training_registration_id.id
        return values

    @http.route()
    def survey_report(self, survey, answer_token=None, **post):
        # Résultats des évaluations du formateur : Direction uniquement (le contrôleur natif lit en sudo).
        # with_user : contrôle avec l'utilisateur réel (pas en superutilisateur)
        if not survey.sudo().with_user(request.env.user)._bsz_can_see_answers():
            raise Forbidden()
        return super().survey_report(survey, answer_token=answer_token, **post)

    @http.route()
    def survey_retry(self, survey_token, answer_token, **post):
        # Une nouvelle tentative de quiz n'est ouverte qu'aux participants encore confirmés.
        answer = request.env['survey.user_input'].sudo().search([('access_token', '=', answer_token)], limit=1)
        registration = answer.training_registration_id
        if registration and (registration.state != 'confirmed'
                             or answer.survey_id == registration.training_id.trainer_survey_id):
            # pas de 2e évaluation du formateur, et plus de quiz après annulation
            return request.redirect('/my/formation/%s' % registration.id)
        return super().survey_retry(survey_token, answer_token, **post)

    def _prepare_survey_finished_values(self, survey, answer, token=False):
        values = super()._prepare_survey_finished_values(survey, answer, token=token)
        if answer and answer.training_registration_id:
            values['bsz_registration'] = answer.training_registration_id
        return values
