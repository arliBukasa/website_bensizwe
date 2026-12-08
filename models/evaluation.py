# -*- coding: utf-8 -*-
"""Évaluations des formations, adossées au module Sondages (survey).

* Évaluation du formateur : « fiche d'évaluation à chaud » standard, copiée par formation
  depuis le modèle ``survey_trainer_evaluation_template`` (une réponse par participant).
* Quiz des apprenants : sondage noté créé depuis la fiche formation et édité dans Sondages
  (questions numériques, choix simple/multiple, texte…), comme dans eLearning.

Seuls les participants (inscription confirmée) obtiennent une réponse : les sondages sont en
accès « sur invitation » + connexion obligatoire ; la réponse est créée côté serveur par
``/my/formation/<id>/evaluation/<kind>`` après contrôle de l'inscription.
"""
from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from markupsafe import Markup

from odoo.tools import html_escape

EVALUATION_KINDS = ('trainer', 'quiz')

# Messages affichés au participant (le portail ne reçoit qu'un code, jamais un texte libre).
EVALUATION_MESSAGES = {
    'not_participant': "Seuls les participants confirmés de la formation peuvent répondre.",
    'unavailable': "Cette évaluation n'est pas encore disponible.",
    'no_user': "Aucun compte utilisateur n'est lié à cette inscription.",
    'trainer_done': "Vous avez déjà évalué cette formation. Merci !",
    'quiz_passed': "Vous avez déjà réussi ce quiz.",
    'no_attempt': "Vous avez utilisé toutes vos tentatives pour ce quiz.",
}


class EvaluationUnavailable(UserError):
    def __init__(self, code):
        self.code = code
        super().__init__(EVALUATION_MESSAGES[code])


TRAINING_USER = 'website_bensizwe.group_training_user'
TRAINING_DIRECTION = 'website_bensizwe.group_training_direction'


class SurveySurvey(models.Model):
    _inherit = 'survey.survey'

    is_trainer_evaluation = fields.Boolean(
        string="Évaluation du formateur", index=True,
        help="Réponses réservées à la Direction (groupe Formation : Direction).")

    def _bsz_check_trainer_flag(self, vals_list):
        """Seule la Direction peut retirer le marqueur (sinon les réponses deviendraient lisibles)."""
        if self.env.su or self.env.user.has_group(TRAINING_DIRECTION):
            return
        if any('is_trainer_evaluation' in vals and not vals['is_trainer_evaluation'] for vals in vals_list)                 and (not self or any(self.mapped('is_trainer_evaluation'))):
            raise AccessError(_("Seule la Direction peut retirer le statut « Évaluation du formateur » d'un sondage."))

    def write(self, vals):
        self._bsz_check_trainer_flag([vals])
        return super().write(vals)

    def _bsz_can_see_answers(self):
        """Réponses visibles par l'utilisateur courant ? (fiches formateur : Direction uniquement)"""
        self.ensure_one()
        return not self.is_trainer_evaluation or self.env.su or self.env.user.has_group(TRAINING_DIRECTION)


class SurveyUserInput(models.Model):
    _inherit = 'survey.user_input'

    training_registration_id = fields.Many2one(
        'website.training.registration', string='Inscription formation', index=True, ondelete='set null')
    training_id = fields.Many2one(
        'website.training', string='Formation', related='training_registration_id.training_id',
        store=True, index=True)


class WebsiteTrainingRegistration(models.Model):
    _inherit = 'website.training.registration'

    survey_input_ids = fields.One2many('survey.user_input', 'training_registration_id', string='Évaluations')
    trainer_eval_state = fields.Selection([
        ('none', 'Non disponible'), ('todo', 'À faire'), ('done', 'Faite'),
    ], compute='_compute_evaluation_status', string='Éval. formateur')
    quiz_state = fields.Selection([
        ('none', 'Non disponible'), ('todo', 'À faire'), ('failed', 'Échoué'),
        ('exhausted', 'Échoué (tentatives épuisées)'), ('passed', 'Réussi'),
    ], compute='_compute_evaluation_status', string='Quiz')
    quiz_score = fields.Float(compute='_compute_evaluation_status', string='Score quiz (%)')

    def _evaluation_inputs(self, survey):
        """Réponses de cette inscription au sondage donné (hors essais), les plus récentes d'abord."""
        self.ensure_one()
        if not survey:
            return self.env['survey.user_input'].sudo()
        return self.env['survey.user_input'].sudo().search([
            ('training_registration_id', '=', self.id),
            ('survey_id', '=', survey.id),
            ('test_entry', '=', False),
        ], order='create_date desc, id desc')

    def _compute_evaluation_status(self):
        for rec in self:
            training = rec.sudo().training_id
            trainer_survey = training.trainer_survey_id.filtered(lambda s: s.active and s.question_ids)
            quiz = training.quiz_survey_id.filtered(lambda s: s.active and s.question_ids)
            if not trainer_survey or rec.state != 'confirmed':
                rec.trainer_eval_state = 'none'
            else:
                done = rec._evaluation_inputs(trainer_survey).filtered(lambda a: a.state == 'done')
                rec.trainer_eval_state = 'done' if done else 'todo'
            rec.quiz_score = 0.0
            if not quiz or rec.state != 'confirmed':
                rec.quiz_state = 'none'
            else:
                done = rec._evaluation_inputs(quiz).filtered(lambda a: a.state == 'done')
                if not done:
                    rec.quiz_state = 'todo'
                else:
                    rec.quiz_score = max(done.mapped('scoring_percentage'))
                    if any(done.mapped('scoring_success')):
                        rec.quiz_state = 'passed'
                    elif rec.user_id and not quiz._has_attempts_left(
                            rec.user_id.partner_id, False, rec._evaluation_invite_token(quiz)):
                        rec.quiz_state = 'exhausted'
                    else:
                        rec.quiz_state = 'failed'

    # ------------------------------------------------------------------
    # Accès participant
    # ------------------------------------------------------------------
    def _evaluation_survey(self, kind):
        self.ensure_one()
        if kind == 'trainer':
            return self.training_id.trainer_survey_id
        if kind == 'quiz':
            return self.training_id.quiz_survey_id
        return self.env['survey.survey']

    def _evaluation_invite_token(self, survey):
        """Jeton d'invitation stable par (inscription, sondage) : les tentatives limitées du sondage
        sont alors comptées pour cette formation, pas pour toutes les formations du candidat."""
        self.ensure_one()
        return 'bsz-%s-%s' % (survey.id, self.id)

    def _get_evaluation_answer(self, kind):
        """Retourne la réponse à ouvrir pour le participant (créée au besoin), ou lève UserError.

        Doit être appelé sur une inscription dont l'appartenance a déjà été contrôlée.
        """
        self.ensure_one()
        if self.state != 'confirmed':
            raise EvaluationUnavailable('not_participant')
        survey = self.sudo()._evaluation_survey(kind)
        if not survey or not survey.active or not survey.question_ids:
            raise EvaluationUnavailable('unavailable')
        user = self.user_id
        if not user:
            raise EvaluationUnavailable('no_user')
        answers = self._evaluation_inputs(survey)
        pending = answers.filtered(lambda a: a.state != 'done')
        if pending:
            return pending[0]
        if answers and kind == 'trainer':
            raise EvaluationUnavailable('trainer_done')
        if answers and kind == 'quiz' and any(answers.mapped('scoring_success')):
            raise EvaluationUnavailable('quiz_passed')
        invite_token = self._evaluation_invite_token(survey)
        if not survey._has_attempts_left(user.partner_id, False, invite_token):
            raise EvaluationUnavailable('no_attempt')
        return survey._create_answer(
            user=user, check_attempts=False, invite_token=invite_token,
            training_registration_id=self.id)


class WebsiteTraining(models.Model):
    _inherit = 'website.training'

    trainer_survey_id = fields.Many2one(
        'survey.survey', string='Évaluation du formateur', copy=False, ondelete='set null',
        help="Fiche d'évaluation à chaud remplie par les participants.")
    quiz_survey_id = fields.Many2one(
        'survey.survey', string='Quiz des apprenants', copy=False, ondelete='set null',
        help="Quiz noté (questions et réponses saisies dans Sondages), réservé aux participants.")

    trainer_eval_count = fields.Integer(groups='website_bensizwe.group_training_direction', compute='_compute_evaluation_stats', string='Évaluations reçues')
    trainer_eval_avg = fields.Float(groups='website_bensizwe.group_training_direction', compute='_compute_evaluation_stats', string='Note moyenne (/5)')
    trainer_eval_summary = fields.Html(groups='website_bensizwe.group_training_direction', compute='_compute_evaluation_stats', string='Synthèse', sanitize=False)
    quiz_done_count = fields.Integer(groups='website_bensizwe.group_training_user', compute='_compute_evaluation_stats', string='Quiz passés')
    quiz_success_count = fields.Integer(groups='website_bensizwe.group_training_user', compute='_compute_evaluation_stats', string='Quiz réussis')
    quiz_avg_score = fields.Float(groups='website_bensizwe.group_training_user', compute='_compute_evaluation_stats', string='Score moyen (%)')

    def _bsz_check_survey_link(self, vals_list):
        if (any({'trainer_survey_id', 'quiz_survey_id'} & {k for k, v in vals.items() if v} for vals in vals_list)
                and not self.env.su and not self.env.user.has_group(TRAINING_USER)):
            raise AccessError(_("Seul le personnel Formation peut lier une fiche d'évaluation ou un quiz."))

    @api.model_create_multi
    def create(self, vals_list):
        self._bsz_check_survey_link(vals_list)
        return super().create(vals_list)

    def write(self, vals):
        # Lien vers les sondages : modifiable uniquement par le personnel Formation (les champs restent
        # lisibles par tous, sinon le formulaire plante pour les utilisateurs sans groupe Formation).
        if ({'trainer_survey_id', 'quiz_survey_id'} & set(vals) and not self.env.su
                and not self.env.user.has_group(TRAINING_USER)):
            raise AccessError(_("Seul le personnel Formation peut lier une fiche d'évaluation ou un quiz."))
        return super().write(vals)

    @api.depends('trainer_survey_id', 'quiz_survey_id', 'registration_ids.state')
    def _compute_evaluation_stats(self):
        Input = self.env['survey.user_input'].sudo()
        for rec in self:
            rec.trainer_eval_count = 0
            rec.trainer_eval_avg = 0.0
            rec.trainer_eval_summary = False
            rec.quiz_done_count = rec.quiz_success_count = 0
            rec.quiz_avg_score = 0.0
            if not rec.id:
                continue
            if rec.trainer_survey_id:
                inputs = Input.search([('training_id', '=', rec.id), ('survey_id', '=', rec.trainer_survey_id.id),
                                       ('state', '=', 'done'), ('test_entry', '=', False),
                                       ('training_registration_id.state', '=', 'confirmed')])
                # F1 : une seule évaluation retenue par inscription (la plus récente)
                latest = {}
                for answer in inputs.sorted(lambda a: (a.create_date, a.id)):
                    latest[answer.training_registration_id.id] = answer
                inputs = Input.browse([a.id for a in latest.values()])
                rec.trainer_eval_count = len(inputs)
                rec.trainer_eval_avg, rec.trainer_eval_summary = rec._trainer_eval_synthesis(inputs)
            if rec.quiz_survey_id:
                inputs = Input.search([('training_id', '=', rec.id), ('survey_id', '=', rec.quiz_survey_id.id),
                                       ('state', '=', 'done'), ('test_entry', '=', False),
                                       ('training_registration_id.state', '=', 'confirmed')])
                # meilleure tentative par inscription
                best = {}
                for answer in inputs:
                    key = answer.training_registration_id.id
                    if key not in best or answer.scoring_percentage > best[key].scoring_percentage:
                        best[key] = answer
                rec.quiz_done_count = len(best)
                rec.quiz_success_count = len([a for a in best.values() if a.scoring_success])
                if best:
                    rec.quiz_avg_score = sum(a.scoring_percentage for a in best.values()) / len(best)

    def _trainer_eval_synthesis(self, inputs):
        """Moyennes /5 par critère des questions matrice (la note = answer_score de la colonne).

        Les matrices ne sont pas notées par le module Sondages en v15 : on calcule ici."""
        lines = inputs.mapped('user_input_line_ids').filtered(
            lambda l: l.answer_type == 'suggestion' and l.matrix_row_id and l.suggested_answer_id
            and not l.skipped)
        if not lines:
            return 0.0, False
        per_row = defaultdict(list)
        for line in lines:
            per_row[(line.question_id, line.matrix_row_id)].append(line.suggested_answer_id.answer_score)
        all_scores = [s for scores in per_row.values() for s in scores]
        overall = sum(all_scores) / len(all_scores)
        parts = ['<table class="table table-sm o_bsz_eval_summary"><tbody>']
        questions = sorted({q for q, _r in per_row}, key=lambda q: (q.sequence, q.id))
        for question in questions:
            rows = sorted([r for q, r in per_row if q == question], key=lambda r: (r.sequence, r.id))
            q_scores = [s for r in rows for s in per_row[(question, r)]]
            parts.append('<tr class="table-active"><th>%s</th><th class="text-end">%.2f / 5</th></tr>' % (
                html_escape(question.title), sum(q_scores) / len(q_scores)))
            for row in rows:
                scores = per_row[(question, row)]
                parts.append('<tr><td>%s</td><td class="text-end">%.2f</td></tr>' % (
                    html_escape(row.value), sum(scores) / len(scores)))
        parts.append('</tbody></table>')
        return overall, ''.join(parts)

    # ------------------------------------------------------------------
    # Création / ouverture des sondages depuis la fiche formation
    # ------------------------------------------------------------------
    def _evaluation_header_html(self):
        self.ensure_one()
        duration = self.duration or ''
        if not duration and self.certificate_hours:
            duration = '%dh%02d' % (int(self.certificate_hours), round((self.certificate_hours % 1) * 60))
        return Markup(
            '<p><strong>Description du cours :</strong> %s<br/>'
            '<strong>Durée du cours :</strong> %s<br/>'
            '<strong>Nom du formateur :</strong> %s</p>'
        ) % (html_escape(self.certificate_title or self.name or ''), html_escape(duration),
             html_escape(self.trainer_name or ''))

    def action_create_trainer_survey(self):
        self.ensure_one()
        if self.trainer_survey_id:
            return self._open_survey(self.trainer_survey_id)
        template = self.env.ref('website_bensizwe.survey_trainer_evaluation_template', raise_if_not_found=False)
        if not template:
            raise UserError(_("Le modèle « Fiche d'évaluation à chaud » est introuvable (archivé ou supprimé ?)."))
        survey = template.with_context(active_test=False).copy({
            'title': _("Évaluation à chaud – %s") % (self.name or ''),
            'description': self._evaluation_header_html() + Markup(template.description or ''),
            'is_trainer_evaluation': True,
            'active': True,
        })
        self.trainer_survey_id = survey
        return self._open_survey(survey)

    def action_create_quiz_survey(self):
        self.ensure_one()
        if self.quiz_survey_id:
            return self._open_survey(self.quiz_survey_id)
        survey = self.env['survey.survey'].create({
            'title': _("Quiz – %s") % (self.name or ''),
            'access_mode': 'token',
            'users_login_required': True,
            'questions_layout': 'page_per_question',
            'scoring_type': 'scoring_without_answers',
            'scoring_success_min': 50.0,
            'is_attempts_limited': True,
            'attempts_limit': 2,
            'description': '<p>Quiz d\'évaluation des acquis de la formation « %s ».</p>' % html_escape(self.name or ''),
        })
        self.quiz_survey_id = survey
        return self._open_survey(survey)

    def action_open_trainer_survey(self):
        self.ensure_one()
        return self._open_survey(self.trainer_survey_id)

    def action_open_quiz_survey(self):
        self.ensure_one()
        return self._open_survey(self.quiz_survey_id)

    def _open_survey(self, survey):
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'survey.survey',
            'res_id': survey.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_view_evaluation_answers(self):
        """Réponses des participants (évaluation + quiz) de cette formation."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('survey.action_survey_user_input')
        action['domain'] = [('training_id', '=', self.id), ('test_entry', '=', False)]
        action['context'] = {'search_default_completed': 1, 'create': False}
        action['name'] = _("Évaluations – %s") % (self.name or '')
        return action
