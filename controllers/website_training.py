from odoo import http
from odoo.http import request
import logging

class WebsiteTrainingController(http.Controller):

    @http.route('/formations/liste', type='json', auth='public')
    def get_paginated_trainings(self, page=1, per_page=6):
        offset = (page - 1) * per_page
        Training = request.env['website.training'].sudo()
        domain = [("is_published", "=", True)]
        # Les formations les plus récentes d'abord (sans date de début : en fin de liste)
        ordered_ids = (Training.search(domain + [('date_start', '!=', False)], order='date_start desc, id desc').ids
                       + Training.search(domain + [('date_start', '=', False)], order='id desc').ids)
        trainings = Training.browse(ordered_ids[offset:offset + per_page])
        total = len(ordered_ids)
        # get the website domain
        #get the base url
        base_url = request.env['ir.config_parameter'].sudo().get_param('web.base.url')
        logging.info(f"================ Domain: {base_url}")
        values = [{
            'name': t.name,
            'date_start': t.date_start,
            'date_end': t.date_end,
            'cout': t.cout,
            'status': t.status,
            # Lien vers l'image (redimensionnée, mise en cache par le navigateur) plutôt que le
            # contenu base64 : la page passait de ~2,8 Mo à quelques Ko de données.
            'header_url': '/web/image/website.training/%s/header/640x400?unique=%s' % (
                t.id, int(t.write_date.timestamp()) if t.write_date else 0) if t.header else False,
            # create url from domain
            

            'url':'/formation/inscription/' + str(t.id),
            'id': t.id,
        } for t in trainings]
        return {
            'trainings': values,
            'page': page,
            'total_pages': (total + per_page - 1) // per_page,
        }
