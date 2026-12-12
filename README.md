<p align="center"><img src="custom_components/goal_api/brand/icon@2x.png" width="128" alt=""></p>

# GOAL API para Home Assistant

Golos de uma equipa em tempo real, por **push**. A [GOAL API](https://goal-api.com) envia um webhook ao Home Assistant a cada golo, sem polling. A integração faz o resto:

- fica só com os jogos da equipa escolhida (pelo nome exato, por isso o «Sporting» de Aruba não conta como Sporting CP) e nas competições escolhidas;
- distingue golos marcados de golos sofridos e deteta golos anulados (correções do resultado);
- vai buscar o marcador, a assistência e o minuto;
- dispara eventos para as automações e mantém sensores (próximo jogo, resultado, último golo).

## Instalação

**HACS:** HACS → ⋮ → Repositórios personalizados → `https://github.com/pinheirofilipem-ux/pine3-goal-api`, categoria *Integration*. Instala «GOAL API» e reinicia o HA.

**Manual:** copia `custom_components/goal_api` para `/config/custom_components/goal_api` e reinicia o HA.

O ícone da integração (`brand/`) aparece a partir do HA 2026.3.

## Configuração

1. Definições → Dispositivos e serviços → Adicionar integração → **GOAL API**.
2. Indica a chave da API (dashboard goal-api.com → My Access) e o nome da equipa (por omissão, «Sporting CP»).
3. Escolhe a equipa certa na lista.
4. Escolhe as competições. Por omissão vêm todas as que a equipa jogou; desliga, por exemplo, os amigáveis. Depois:
   - **ID do webhook:** mantém o gerado ou reutiliza um ID que já tenhas aberto no proxy. Atrás do Cloudflare Access, por exemplo, é o ID que tem a regra de *Bypass* no path `api/webhook/<ID>`.
   - **Segredo de assinatura** (recomendado): o segredo do endpoint no dashboard da GOAL API. Com ele, webhooks sem assinatura válida são rejeitados (HTTP 401).
5. No dashboard da GOAL API (Webhooks), cria o endpoint:
   - **URL:** o que aparece no passo 4 e no sensor de diagnóstico *URL do webhook*;
   - **Eventos:** `goal.scored`, `score.changed`, `match.started` e `match.finished`;
   - **League IDs:** os mostrados no passo 4.
6. O «Send test» do dashboard chega ao HA mas não dispara nada, porque usa equipas fictícias. Para testar automações, usa a ação **GOAL API: Simular golo** (ver abaixo).

> Se uma automação já usa o mesmo ID de webhook (por exemplo, uma automação de captura feita antes), a integração recusa arrancar com um erro a dizê-lo. Apaga ou desativa essa automação e recarrega a integração.

## Eventos

| Evento | Quando |
|---|---|
| `goal_api_goal` | A equipa marcou (de imediato, sem marcador). |
| `goal_api_goal_details` | O mesmo golo, poucos segundos depois, com `player`, `assist`, `minute` e `own_goal`. É sempre disparado; se o marcador não for encontrado a tempo, `player` vem vazio. |
| `goal_api_goal_against` | O adversário marcou. |
| `goal_api_goal_cancelled` | O resultado da equipa desceu (golo anulado, por exemplo pelo VAR). |
| `goal_api_match_started` / `goal_api_match_finished` | Início e fim de jogo. |

Dados comuns: `fixture_id`, `league`, `league_id`, `home_team`, `away_team`, `home_score`, `away_score`, `team`, `opponent`, `is_home`, `team_score`, `opponent_score`, `status` e `test` (`true` nas simulações).

## Sensores

- **Próximo jogo:** timestamp do pontapé de saída, com `opponent`, `home`, `competition` e `stadium`. Atualiza a cada 30 min, ou seja, 48 pedidos por dia.
- **Resultado:** por exemplo «Gil Vicente 0-4 Sporting CP». É atualizado pelos webhooks.
- **Último golo:** o marcador, com o minuto e o resultado nos atributos. Mantém-se entre reinícios.
- **URL do webhook:** sensor de diagnóstico com o URL a colar no dashboard.

Cada golo marcado gasta 1 a 4 pedidos à API (a procura do marcador). O plano grátis dá 1000 pedidos por dia.

## Exemplo: fita LED da TV e relógio AMOLED

```yaml
alias: Golo do Sporting
mode: parallel  # as luzes e o relógio correm ao mesmo tempo
max: 10
triggers:
  - trigger: event
    event_type: goal_api_goal
    id: golo
  - trigger: event
    event_type: goal_api_goal_details
    id: detalhes
  - trigger: event
    event_type: goal_api_goal_cancelled
    id: anulado
actions:
  - choose:
      - conditions: "{{ trigger.id == 'golo' }}"
        sequence:
          - action: scene.create
            data:
              scene_id: antes_do_golo
              snapshot_entities: [light.tv_led_strip]
          - repeat:
              count: 5
              sequence:
                - action: light.turn_on
                  target: {entity_id: light.tv_led_strip}
                  data: {rgb_color: [0, 160, 0], brightness: 255}
                - delay: "00:00:00.5"
                - action: light.turn_on
                  target: {entity_id: light.tv_led_strip}
                  data: {rgb_color: [255, 255, 255], brightness: 255}
                - delay: "00:00:00.5"
          - action: scene.turn_on
            target: {entity_id: scene.antes_do_golo}
      - conditions: "{{ trigger.id == 'detalhes' }}"
        sequence:
          - action: esphome.relogio_goal
            data:
              player: "{{ trigger.event.data.player }}"
              minute: "{{ trigger.event.data.minute }}"
              home_score: "{{ trigger.event.data.home_score }}"
              away_score: "{{ trigger.event.data.away_score }}"
      - conditions: "{{ trigger.id == 'anulado' }}"
        sequence:
          - action: esphome.relogio_goal_cancelled
```

Se a TV vier atrasada em relação aos webhooks, põe um `delay` no início de cada ramo.

## Testar sem jogo

Ferramentas de programador → Ações → **GOAL API: Simular golo**. Opções:

- **Golo sofrido:** simula um golo do adversário em vez de um golo da equipa.
- **Jogo em casa:** a equipa joga em casa.
- **ID do jogo:** com um jogo real, o marcador é procurado a sério. Por exemplo, `cmu74kdeupchqqu07mjwp358q` com «Golos da equipa» = 1, «Golos do adversário» = 0 e «Jogo em casa» desligado dá «R. Zalazar, 49'».

## Desenvolvimento

```bash
pip install pytest-homeassistant-custom-component
pytest            # testes da lógica e da integração num HA de teste
python3 tools/make_icon.py   # volta a gerar o ícone
```

Integração não oficial, sem ligação à GOAL API. Os dados e as condições de uso são os da GOAL API.
