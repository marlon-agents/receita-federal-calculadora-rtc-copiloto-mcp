# Política de Segurança

## Versões Suportadas

| Versão | Suporte de Segurança |
| --- | :---: |
| `1.0.x` (branch `main`) | Sim |

## Boas Práticas Integradas

- **XML seguro (`lxml`)**: o parser XML desabilita explicitamente resolução de entidades externas (`resolve_entities=False`, `no_network=True`) para prevenir ataques XXE e SSRF.
- **Segredos e variáveis de ambiente**: nunca versione chaves (`GEMINI_API_KEY`, `OPENAI_API_KEY`) nem arquivos `.env`; utilize `.env.example` apenas como modelo.
- **Modo offline determinístico**: quando operado com `RFB_MODE=sandbox` e sem chaves de LLM, o servidor não realiza nenhuma chamada de rede externa.

## Como Reportar uma Vulnerabilidade

Caso identifique uma falha de segurança (por exemplo, injeção em XML, exposição indevida de dados fiscais, SSRF ou execução arbitrária):

1. **Não abra uma issue pública** contendo detalhes exploráveis.
2. Utilize a aba **Security -> Advisories -> Report a vulnerability** no repositório GitHub (`marlonferreira1800-hue/receita-federal-calculadora-rtc-copiloto-mcp`) ou entre em contato de forma privada com os mantenedores.
3. Inclua passos mínimos de reprodução, versão afetada e impacto estimado.

Confirmaremos o recebimento em até 48 horas úteis e trabalharemos em uma correção prioritária com divulgação coordenada.
